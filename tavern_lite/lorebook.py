from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .core import (
    _active_session_path,
    _extract_gm_secrets,
    _git_commit_quiet,
    _load_warm_cursor,
    _parse_session_turns,
    _read_yaml,
    _render_markdown,
    _scenario_dir,
    _slugify,
    _split_frontmatter,
    _strip_gm_secrets,
    _sync_fts_index,
    _vault,
    mcp,
)

def _load_lore_entries(sdir: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    sdir_res = sdir.resolve()
    for cat in ("cast", "lore", "threads", "chronicle"):
        d = sdir / cat
        if not d.exists():
            continue
        for p in sorted(d.glob("*.md")):
            if not p.resolve().is_relative_to(sdir_res):
                continue
            if cat == "chronicle" and p.name.lower() == "story-so-far.md":
                continue
            raw = p.read_text(encoding="utf-8")
            fm, body = _split_frontmatter(raw)
            name = str(fm.get("name") or fm.get("title") or p.stem)
            triggers = []
            for key in ("triggers", "aliases"):
                val = fm.get(key) or []
                if isinstance(val, str):
                    triggers.append(val)
                elif isinstance(val, list):
                    triggers.extend([str(v) for v in val if v])
            # Chronicles only auto-trigger on explicit triggers/aliases or [[wikilinks]]
            if cat != "chronicle":
                triggers.append(name)
                triggers.append(p.stem.replace("-", " "))
            wikilinks = re.findall(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]", body)
            entries.append(
                {
                    "category": cat,
                    "slug": p.stem,
                    "rel_path": f"{cat}/{p.name}",
                    "name": name,
                    "frontmatter": fm,
                    "body": body.strip(),
                    "triggers": list(dict.fromkeys([t.strip() for t in triggers if t and len(t.strip()) >= 2])),
                    "always_include": bool(fm.get("always_include", False)),
                    "status": str(fm.get("status", "active")).lower(),
                    "wikilinks": [w.strip().lower() for w in wikilinks],
                }
            )
    return entries


def _scan_triggers_internal(
    sdir: Path,
    text: str,
    include_gm_secrets: bool = True,
    include_always_on: bool = True,
    force_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    entries = _load_lore_entries(sdir)
    force_set = {n.strip().lower() for n in (force_names or []) if n and n.strip()}
    explicit_links = {w.strip().lower() for w in re.findall(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]", text)}

    matched: dict[str, tuple[dict[str, Any], list[str]]] = {}

    for entry in entries:
        reasons: list[str] = []
        slug_l = entry["slug"].lower()
        name_l = entry["name"].lower()

        if entry["status"] in ("archived", "closed", "resolved"):
            if slug_l in explicit_links or name_l in explicit_links:
                reasons.append("explicit-wikilink")
            else:
                continue

        if include_always_on and entry["always_include"]:
            reasons.append("always_include")
        if slug_l in force_set or name_l in force_set:
            reasons.append("present_in_scene")
        if slug_l in explicit_links or name_l in explicit_links:
            reasons.append("wikilink")

        for trig in entry["triggers"]:
            if re.search(rf"(?i)\b{re.escape(trig)}\b", text):
                reasons.append(f"keyword:{trig}")
                break

        if reasons:
            matched[entry["rel_path"]] = (entry, reasons)

    hop_targets: set[str] = set()
    for entry, _ in matched.values():
        hop_targets.update(entry["wikilinks"])

    for entry in entries:
        if entry["rel_path"] in matched:
            continue
        if entry["status"] in ("archived", "closed", "resolved"):
            continue
        if entry["slug"].lower() in hop_targets or entry["name"].lower() in hop_targets:
            matched[entry["rel_path"]] = (entry, ["linked-from-match"])

    output = []
    for entry, reasons in matched.values():
        body = entry["body"] if include_gm_secrets else _strip_gm_secrets(entry["body"])
        output.append(
            {
                "rel_path": entry["rel_path"],
                "category": entry["category"],
                "slug": entry["slug"],
                "name": entry["name"],
                "matched_by": reasons,
                "frontmatter": entry["frontmatter"],
                "content": body,
            }
        )
    return output


@mcp.tool()
def scan_lore_triggers(
    scenario: str,
    text: str,
    include_gm_secrets: bool = True,
    include_always_on: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Scan text for SillyTavern-style keyword/alias triggers and 1-hop [[wikilinks]] across cast, lore, and threads."""
    sdir = _scenario_dir(scenario, vault_path)
    matches = _scan_triggers_internal(sdir, text, include_gm_secrets=include_gm_secrets, include_always_on=include_always_on)
    return {"scenario": sdir.name, "match_count": len(matches), "matches": matches}


_SCENE_BREAK_COMMENT_RE = re.compile(
    r"<!--\s*scene-break:[^(]*\(\s*turns\s+(\d+)\s*-\s*(\d+)\s*\)"
    r"(?:\s*\|\s*witnesses:\s*([^|>]*?))?"
    r"(?:\s*\|\s*phases:\s*([^>]*?))?\s*-->",
    re.IGNORECASE,
)


def _resolve_session_hit_witnesses(
    sdir: Path,
    scen_rel: str,
    pub_snip: str,
    tokens: list[str],
    cast_entries: list[dict[str, Any]],
    state: dict[str, Any],
) -> dict[str, Any]:
    """
    Locate the best-matching turn in `sessions/session-NN.md` for an FTS5 snippet and
    resolve who witnessed that turn (explicit digest/divider witnesses first, or local
    turn-window cast inference for legacy sessions).
    """
    spath = sdir / scen_rel
    if not spath.exists():
        return {}
    raw = spath.read_text(encoding="utf-8", errors="ignore")
    _, turns = _parse_session_turns(raw)
    if not turns:
        return {}

    clean_snip = re.sub(r"[«»…]+", " ", pub_snip or "").strip()
    snip_chunks = [c.strip().lower() for c in re.split(r"\s{2,}|\n+", clean_snip) if len(c.strip()) >= 12]
    tok_lows = [t.lower() for t in tokens if t]

    best_turn = None
    best_score = -1
    for t in turns:
        c_low = t["content"].lower()
        score = 0
        for ch in snip_chunks:
            if ch in c_low:
                score += 10
        for tk in tok_lows:
            if tk in c_low:
                score += 2
        if "«" in (pub_snip or ""):
            for hi in re.findall(r"«([^»]+)»", pub_snip):
                if hi.lower() in c_low:
                    score += 5
        if score > best_score:
            best_score = score
            best_turn = t

    if not best_turn or best_score <= 0:
        return {}

    t_idx = int(best_turn["index"])
    meta_out: dict[str, Any] = {
        "matched_turn": {
            "index": t_idx,
            "role": best_turn["role"],
            "stamp": best_turn.get("meta") or "",
        }
    }

    # 1. Active session state.yaml scene_digests (segments -> cast_phases -> witnesses)
    if str(state.get("active_session") or "") == scen_rel:
        for d in state.get("scene_digests") or []:
            if not isinstance(d, dict):
                continue
            ds = int(d.get("start_turn") or 0)
            de = int(d.get("end_turn") or 0)
            if ds <= t_idx <= de:
                for seg in d.get("segments") or []:
                    if isinstance(seg, dict) and seg.get("start_turn") and seg.get("end_turn"):
                        if int(seg["start_turn"]) <= t_idx <= int(seg["end_turn"]) and seg.get("witnesses"):
                            meta_out["witnesses"] = list(seg["witnesses"])
                            meta_out["witness_source"] = "scene_segment"
                            return meta_out
                for ph in d.get("cast_phases") or []:
                    if isinstance(ph, dict) and ph.get("start_turn") and ph.get("end_turn"):
                        if int(ph["start_turn"]) <= t_idx <= int(ph["end_turn"]) and ph.get("witnesses"):
                            meta_out["witnesses"] = list(ph["witnesses"])
                            meta_out["witness_source"] = "cast_phase"
                            return meta_out
                if d.get("witnesses"):
                    meta_out["witnesses"] = list(d["witnesses"])
                    meta_out["witness_source"] = "scene_digest"
                    return meta_out

    # 2. Embedded <!-- scene-break: ... | witnesses: ... | phases: ... --> comments in session file
    scene_ranges: list[tuple[int, int]] = []
    for m in _SCENE_BREAK_COMMENT_RE.finditer(raw):
        s_start, s_end = int(m.group(1)), int(m.group(2))
        scene_ranges.append((s_start, s_end))
        if s_start <= t_idx <= s_end:
            phases_str = (m.group(4) or "").strip()
            if phases_str:
                for item in phases_str.split(";"):
                    if "=" not in item or "-" not in item:
                        continue
                    rng_part, wit_part = item.split("=", 1)
                    ps, pe = rng_part.strip().split("-", 1)
                    if ps.isdigit() and pe.isdigit() and int(ps) <= t_idx <= int(pe):
                        wits = [w.strip() for w in wit_part.split("+") if w.strip()]
                        if wits:
                            meta_out["witnesses"] = wits
                            meta_out["witness_source"] = "divider_phase"
                            return meta_out
            wit_str = (m.group(3) or "").strip()
            if wit_str:
                wits = [w.strip() for w in wit_str.split(",") if w.strip()]
                if wits:
                    meta_out["witnesses"] = wits
                    meta_out["witness_source"] = "divider"
                    return meta_out

    # 3. Legacy session fallback: infer present cast from tight ±2 turn window bounded by scene breaks
    win_min, win_max = 1, turns[-1]["index"]
    for s_start, s_end in scene_ranges:
        if s_start <= t_idx <= s_end:
            win_min, win_max = s_start, s_end
            break
    else:
        if scene_ranges and t_idx > scene_ranges[-1][1]:
            win_min = scene_ranges[-1][1] + 1

    lo = max(win_min, t_idx - 2)
    hi = min(win_max, t_idx + 2)
    local_text = "\n".join(t["content"] for t in turns if lo <= int(t["index"]) <= hi)
    inferred: list[str] = []
    for ce in cast_entries:
        c_type = str((ce.get("frontmatter") or {}).get("type") or "npc").lower()
        if c_type == "pc":
            inferred.append(ce["slug"])
            continue
        for trig in ce.get("triggers") or []:
            # Skip apartment unit triggers ("Unit 2A"/"Unit 2B") when inferring physical presence
            if trig.lower().startswith("unit "):
                continue
            if re.search(rf"(?i)\b{re.escape(trig)}\b", local_text):
                inferred.append(ce["slug"])
                break
    if inferred:
        meta_out["inferred_witnesses"] = list(dict.fromkeys(inferred))
        meta_out["witness_source"] = "local_turn_window"
    return meta_out


def _search_vault_internal(
    root: Path,
    sdir: Path,
    query: str,
    scope: str = "all",
    limit: int = 8,
    include_gm_secrets: bool = True,
) -> dict[str, Any]:
    conn = _sync_fts_index(root)
    tokens = re.findall(r"[A-Za-z0-9_']+", query)
    if not tokens:
        conn.close()
        return {"scenario": sdir.name, "query": query, "scope": scope, "results": []}
    fts_query = " OR ".join(f'"{t}"' for t in tokens)

    where_clauses = ["scenario = ?"]
    params: list[Any] = [sdir.name]
    if scope != "all":
        where_clauses.append("category = ?")
        params.append(scope)
    if not include_gm_secrets:
        where_clauses.append("category != 'gm-notes'")

    sql = f"""
        SELECT
            rel_path,
            category,
            title,
            snippet(docs_fts, 4, '«', '»', '…', 24) AS public_snippet,
            snippet(docs_fts, 5, '«', '»', '…', 18) AS secret_snippet,
            bm25(docs_fts) AS rank
        FROM docs_fts
        WHERE docs_fts MATCH ? AND {' AND '.join(where_clauses)}
        ORDER BY rank
        LIMIT ?
    """
    rows = conn.execute(sql, [fts_query, *params, max(1, min(25, limit))]).fetchall()
    conn.close()

    prefix = f"scenarios/{sdir.name}/"
    state = _read_yaml(sdir / "state.yaml") if (sdir / "state.yaml").exists() else {}
    cast_entries = [e for e in _load_lore_entries(sdir) if e["category"] == "cast"]

    results = []
    for rel_path, cat, title, pub_snip, sec_snip, rank in rows:
        scen_rel = rel_path[len(prefix) :] if rel_path.startswith(prefix) else rel_path
        item: dict[str, Any] = {
            "rel_path": scen_rel,
            "vault_rel_path": rel_path,
            "category": cat,
            "title": title,
            "snippet": pub_snip,
            "score": round(float(rank), 4),
        }
        if cat == "sessions":
            item.update(_resolve_session_hit_witnesses(sdir, scen_rel, pub_snip, tokens, cast_entries, state))
        elif cat == "cast":
            item["witnesses"] = [Path(scen_rel).stem]
            item["witness_source"] = "character_card"
        elif cat == "chronicle":
            item["epistemic_note"] = (
                "Omniscient chronicle recap — verify against each present NPC's Knowledge Boundary "
                "or session witness tags before letting an NPC recall an unwitnessed event."
            )
        if include_gm_secrets and sec_snip and "«" in sec_snip:
            item["gm_secret_snippet"] = sec_snip
        results.append(item)
    return {"scenario": sdir.name, "query": query, "scope": scope, "results": results}


@mcp.tool()
def search_vault(
    scenario: str,
    query: str,
    scope: str = "all",
    limit: int = 8,
    include_gm_secrets: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Full-text SQLite FTS5 search across a scenario's cast, lore, threads, chronicles, sessions, and gm-notes."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    return _search_vault_internal(root, sdir, query, scope=scope, limit=limit, include_gm_secrets=include_gm_secrets)


@mcp.tool()
def get_entry(
    scenario: str,
    path_or_name: str,
    include_gm_secrets: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Read a specific cast, lore, thread, chronicle, or gm-notes entry by relative path or slug/name."""
    sdir = _scenario_dir(scenario, vault_path)
    target = (sdir / path_or_name).resolve()
    if target.exists() and target.is_file() and target.is_relative_to(sdir.resolve()):
        found = target
    else:
        slug = _slugify(path_or_name.replace(".md", ""))
        found = None
        for cat in ("cast", "lore", "threads", "chronicle", "gm-notes", "sessions"):
            cand = sdir / cat / f"{slug}.md"
            if cand.exists():
                found = cand
                break
        if found is None:
            for p in sdir.rglob("*.md"):
                if p.stem.lower() == path_or_name.lower():
                    found = p
                    break
    if not found:
        raise ValueError(f"Entry not found in scenario {sdir.name!r}: {path_or_name}")
    found_res = found.resolve()
    if not found_res.is_relative_to(sdir.resolve()):
        raise ValueError("Invalid entry path (symlink outside scenario directory).")

    raw = found_res.read_text(encoding="utf-8")
    fm, body = _split_frontmatter(raw)
    has_secrets = bool(_extract_gm_secrets(body))
    display_body = body.strip() if include_gm_secrets else _strip_gm_secrets(body)
    return {
        "rel_path": found.relative_to(sdir).as_posix(),
        "abs_path": str(found),
        "frontmatter": fm,
        "has_gm_secrets": has_secrets,
        "content": display_body,
        "raw": raw if include_gm_secrets else _render_markdown(fm, display_body),
    }


@mcp.tool()
def upsert_entry(
    scenario: str,
    category: str,
    slug: str,
    title: str,
    body: str,
    frontmatter: dict[str, Any] | None = None,
    gm_secrets: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Create or update a Markdown vault entry in cast, lore, threads, chronicle, or gm-notes."""
    valid_cats = {"cast", "lore", "threads", "chronicle", "gm-notes"}
    if category not in valid_cats:
        raise ValueError(f"category must be one of {sorted(valid_cats)}")

    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    clean_slug = _slugify(slug)
    path = sdir / category / f"{clean_slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)

    existing_fm: dict[str, Any] = {}
    if path.exists():
        existing_fm, _ = _split_frontmatter(path.read_text(encoding="utf-8"))

    merged_fm = {**existing_fm, **(frontmatter or {})}
    if category == "cast":
        merged_fm.setdefault("type", "npc")
        merged_fm.setdefault("name", title)
        merged_fm.setdefault("triggers", [title])
        merged_fm.setdefault("aliases", [])
        merged_fm.setdefault("always_include", False)
        merged_fm.setdefault("status", "active")
    elif category == "lore":
        merged_fm.setdefault("type", "lore")
        merged_fm.setdefault("name", title)
        merged_fm.setdefault("triggers", [title])
        merged_fm.setdefault("aliases", [])
        merged_fm.setdefault("always_include", False)
    elif category == "threads":
        merged_fm.setdefault("type", "thread")
        merged_fm.setdefault("title", title)
        merged_fm.setdefault("status", "open")
        merged_fm.setdefault("triggers", [])
    else:
        merged_fm.setdefault("type", category)
        merged_fm.setdefault("title", title)

    final_body = body.strip()
    if gm_secrets and "## GM Secrets" not in final_body:
        final_body = f"{final_body}\n\n## GM Secrets\n{gm_secrets.strip()}"

    path.write_text(_render_markdown(merged_fm, final_body), encoding="utf-8")
    _sync_fts_index(root).close()
    return {
        "rel_path": path.relative_to(sdir).as_posix(),
        "frontmatter": merged_fm,
        "status": "updated" if existing_fm else "created",
    }


_KB_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "into", "onto",
        "over", "under", "after", "before", "while", "where", "when", "were",
        "was", "are", "had", "has", "have", "her", "his", "she", "him", "they",
        "them", "their", "you", "your", "jan", "feb", "mar", "apr", "may", "jun",
        "jul", "aug", "sep", "sept", "oct", "nov", "dec", "mon", "tue", "wed",
        "thu", "fri", "sat", "sun",
    }
)

_DATE_PREFIX_RE = re.compile(
    r"^\*{0,2}\s*("
    r"\d{4}-\d{2}-\d{2}"
    r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}"
    r"|(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}"
    r")",
    re.IGNORECASE,
)


def _extract_bullet_date_key(text: str) -> str:
    clean = re.sub(r"^[-*]\s*", "", text.strip())
    m = _DATE_PREFIX_RE.match(clean)
    if not m:
        return ""
    raw = m.group(1).lower().replace(",", "")
    raw = re.sub(r"^(mon|tue|wed|thu|fri|sat|sun)[a-z]*\s+", "", raw)
    # Normalize "oct 1 2026" and "2026-10-01" to comparable form
    months = {
        "jan": "01", "feb": "02", "mar": "03", "apr": "04",
        "may": "05", "jun": "06", "jul": "07", "aug": "08",
        "sep": "09", "sept": "09", "oct": "10", "nov": "11", "dec": "12",
    }
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", raw)
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
    m_txt = re.match(r"^([a-z]+)\s+(\d{1,2})\s+(\d{4})$", raw)
    if m_txt and m_txt.group(1)[:3] in months:
        mm = months[m_txt.group(1)[:3]]
        return f"{m_txt.group(3)}-{mm}-{int(m_txt.group(2)):02d}"
    return raw


def _kb_tokens(text: str) -> set[str]:
    clean = re.sub(r"^[-*]\s*", "", text.strip())
    clean = _DATE_PREFIX_RE.sub("", clean)
    words = re.findall(r"[a-zA-Z0-9']+", clean.lower())
    return {w for w in words if len(w) >= 3 and not w.isdigit() and w not in _KB_STOPWORDS}


def _merge_knowledge_section(text: str, new_bullets: list[str]) -> tuple[str, int, int]:
    """
    Append or merge bullets into `## Knowledge Boundary`, automatically deduplicating
    exact repeats and merging same-date high-overlap play-by-play updates in place.
    Returns (updated_text, added_count, merged_count).
    """
    cleaned_new = [re.sub(r"^[-*]\s*", "", b.strip()).strip() for b in new_bullets if b and b.strip()]
    if not cleaned_new:
        return text, 0, 0

    pattern = re.compile(r"(?ms)(^##\s+Knowledge Boundary\b\s*\n)(.*?)(?=^##\s|\Z)")
    m = pattern.search(text)
    if not m:
        lines_to_add = "\n".join(f"- {b}" for b in dict.fromkeys(cleaned_new))
        return f"{text.rstrip()}\n\n## Knowledge Boundary\n{lines_to_add}\n", len(cleaned_new), 0

    heading_line = m.group(1)
    sec_body = m.group(2)
    raw_lines = [ln for ln in sec_body.splitlines() if ln.strip()]
    existing: list[str] = []
    for ln in raw_lines:
        s = ln.strip()
        existing.append(s[2:].strip() if s.startswith("- ") or s.startswith("* ") else s)

    added = 0
    merged = 0
    for cand in cleaned_new:
        cand_norm = re.sub(r"[^a-z0-9]+", " ", cand.lower()).strip()
        if any(re.sub(r"[^a-z0-9]+", " ", ex.lower()).strip() == cand_norm for ex in existing):
            continue

        cand_date = _extract_bullet_date_key(cand)
        cand_toks = _kb_tokens(cand)
        replaced_idx: int | None = None

        if cand_toks and existing:
            # Inspect recent bullets (up to last 6) for same-date play-by-play overlap
            start_scan = max(0, len(existing) - 6)
            best_score = 0.0
            for idx in range(start_scan, len(existing)):
                ex = existing[idx]
                ex_date = _extract_bullet_date_key(ex)
                if cand_date and ex_date and cand_date != ex_date:
                    continue
                ex_toks = _kb_tokens(ex)
                if not ex_toks:
                    continue
                inter = len(cand_toks & ex_toks)
                union = len(cand_toks | ex_toks)
                min_len = min(len(cand_toks), len(ex_toks))
                jaccard = inter / union if union else 0.0
                overlap = inter / min_len if min_len else 0.0
                if (jaccard >= 0.48 or (min_len >= 4 and overlap >= 0.68)) and max(jaccard, overlap) > best_score:
                    best_score = max(jaccard, overlap)
                    replaced_idx = idx

        if replaced_idx is not None:
            old_b = existing[replaced_idx]
            if len(cand) >= int(len(old_b) * 0.85):
                existing[replaced_idx] = cand
                merged += 1
            # Else candidate is a shorter subset of an already fuller bullet -> skip cleanly
        else:
            existing.append(cand)
            added += 1

    rendered_sec = f"{heading_line}" + "\n".join(f"- {b}" for b in existing) + "\n\n"
    return text[: m.start()] + rendered_sec + text[m.end() :], added, merged


def _allowed_clerk_witnesses(sdir: Path) -> set[str]:
    """
    Compute the set of cast slugs who were actually ON-SCREEN (`present_cast`)
    during the unreviewed clerk window (or current state).
    """
    state = _read_yaml(sdir / "state.yaml")
    allowed: set[str] = {_slugify(str(c)) for c in (state.get("present_cast") or []) if str(c).strip()}

    cursor = _load_warm_cursor(sdir)
    last_clerk_turn = int(cursor.get("last_clerk_turn") or 0)
    scene_start = max(1, int(state.get("scene_start_turn") or 1))
    window_start = max(scene_start, last_clerk_turn + 1)

    spath = _active_session_path(sdir)
    latest_turn = window_start
    if spath and spath.exists():
        _, turns = _parse_session_turns(spath.read_text(encoding="utf-8"))
        if turns:
            latest_turn = turns[-1]["index"]

    phases = list(state.get("scene_cast_phases") or [])
    for i, ph in enumerate(phases):
        if not isinstance(ph, dict):
            continue
        p_start = int(ph.get("start_turn") or scene_start)
        p_end = int(phases[i + 1].get("start_turn") - 1) if (i + 1 < len(phases) and isinstance(phases[i + 1], dict)) else latest_turn
        if p_end >= window_start and p_start <= latest_turn:
            for c in ph.get("present_cast") or []:
                if str(c).strip():
                    allowed.add(_slugify(str(c)))

    # Expand aliases/names from cast frontmatter so either 'alex' or 'alex-rivera' resolves cleanly
    if (sdir / "cast").exists():
        expanded: set[str] = set()
        for p in (sdir / "cast").glob("*.md"):
            fm, _ = _split_frontmatter(p.read_text(encoding="utf-8"))
            aliases = {_slugify(p.stem), _slugify(str(fm.get("name") or ""))}
            for a in fm.get("aliases") or []:
                if a:
                    aliases.add(_slugify(str(a)))
            if aliases & allowed:
                expanded.add(p.stem)
        allowed.update(expanded)
    return allowed


@mcp.tool()
def update_npc_state(
    scenario: str,
    slug: str,
    mood: str | None = None,
    location: str | None = None,
    relationship_to_pc: str | None = None,
    current_focus: str | None = None,
    add_knowledge: list[str] | None = None,
    add_gm_secret: str | None = None,
    enforce_witness: bool = False,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Quickly update an NPC card's mood, location, relationship summary, current focus, positive knowledge boundary, or GM secrets."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    npc_slug = _slugify(slug)
    path = sdir / "cast" / f"{npc_slug}.md"
    if not path.exists():
        raise ValueError(f"NPC file not found: {path}")

    if enforce_witness:
        allowed = _allowed_clerk_witnesses(sdir)
        if allowed and npc_slug not in allowed:
            return {
                "rel_path": path.relative_to(sdir).as_posix(),
                "skipped_offscreen": True,
                "warning": (
                    f"Blocked clerk mutation on off-screen NPC {npc_slug!r} "
                    f"(on-screen witnesses: {sorted(allowed)}). Off-screen NPCs cannot learn "
                    "unwitnessed scene events; use record_npc_clue only for direct sensory near-misses."
                ),
            }

    fm, body = _split_frontmatter(path.read_text(encoding="utf-8"))
    if mood is not None:
        fm["mood"] = mood
    if location is not None:
        fm["location"] = location
    if relationship_to_pc is not None:
        fm["relationship_to_pc"] = relationship_to_pc

    def _append_to_section(text: str, heading: str, bullets: list[str]) -> str:
        lines_to_add = "\n".join(f"- {re.sub(r'^[-*]\\s*', '', b.strip())}" for b in bullets if b and b.strip())
        if not lines_to_add:
            return text
        pattern = re.compile(rf"(?ms)(^##\s+{re.escape(heading)}\b.*?)(?=^##\s|\Z)")
        m = pattern.search(text)
        if m:
            section = m.group(1).rstrip()
            replacement = f"{section}\n{lines_to_add}\n\n"
            return text[: m.start()] + replacement + text[m.end() :]
        return f"{text.rstrip()}\n\n## {heading}\n{lines_to_add}\n"

    def _replace_section(text: str, heading: str, new_body: str) -> str:
        clean = new_body.strip()
        if not clean:
            return text
        block = f"## {heading}\n{clean}\n\n"
        pattern = re.compile(rf"(?ms)^##\s+{re.escape(heading)}\b.*?(?=^##\s|\Z)")
        m = pattern.search(text)
        if m:
            return text[: m.start()] + block + text[m.end() :]
        return f"{text.rstrip()}\n\n{block.rstrip()}\n"

    kb_added = 0
    kb_merged = 0
    if current_focus is not None and current_focus.strip():
        body = _replace_section(body, "Current Focus", current_focus)
    if add_knowledge:
        body, kb_added, kb_merged = _merge_knowledge_section(body, add_knowledge)
    if add_gm_secret:
        body = _append_to_section(body, "GM Secrets", [add_gm_secret])

    path.write_text(_render_markdown(fm, body), encoding="utf-8")
    _sync_fts_index(root).close()
    return {
        "rel_path": path.relative_to(sdir).as_posix(),
        "mood": fm.get("mood"),
        "location": fm.get("location"),
        "relationship_to_pc": fm.get("relationship_to_pc"),
        "current_focus_updated": bool(current_focus and current_focus.strip()),
        "knowledge_added": kb_added,
        "knowledge_merged_in_place": kb_merged,
    }


@mcp.tool()
def update_thread(
    scenario: str,
    slug: str,
    title: str | None = None,
    status: str | None = None,
    stakes: str | None = None,
    add_leads: list[str] | None = None,
    resolve_leads: list[str] | None = None,
    add_triggers: list[str] | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Incrementally update an existing thread's status, stakes, Open Leads, or triggers without rewriting the whole file."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    thread_slug = _slugify(slug)
    path = sdir / "threads" / f"{thread_slug}.md"
    if not path.exists():
        raise ValueError(f"Thread file not found: {path}. Use upsert_entry(category='threads') to create a new thread.")

    fm, body = _split_frontmatter(path.read_text(encoding="utf-8"))
    if title is not None and title.strip():
        fm["title"] = title.strip()
    if status is not None and status.strip():
        fm["status"] = status.strip().lower()
    if add_triggers:
        existing_trigs = list(fm.get("triggers") or [])
        low_set = {str(t).strip().lower() for t in existing_trigs}
        for t in add_triggers:
            clean_t = str(t or "").strip()
            if clean_t and clean_t.lower() not in low_set:
                existing_trigs.append(clean_t)
                low_set.add(clean_t.lower())
        fm["triggers"] = existing_trigs

    if stakes is not None and stakes.strip():
        clean_stakes = stakes.strip()
        block = f"## Stakes & Situation\n{clean_stakes}\n\n"
        pat = re.compile(r"(?ms)^##\s+Stakes\s*&\s*Situation\b.*?(?=^##\s|\Z)")
        m = pat.search(body)
        if m:
            body = body[: m.start()] + block + body[m.end() :]
        else:
            body = f"{block}{body.lstrip()}"

    leads_removed = 0
    leads_added = 0
    if resolve_leads or add_leads:
        pat_leads = re.compile(r"(?ms)(^##\s+Open Leads\b\s*\n)(.*?)(?=^##\s|\Z)")
        m_leads = pat_leads.search(body)
        existing_leads: list[str] = []
        if m_leads:
            for ln in m_leads.group(2).splitlines():
                s = ln.strip()
                if not s:
                    continue
                existing_leads.append(s[2:].strip() if s.startswith("- ") or s.startswith("* ") else s)

        if resolve_leads:
            needles = [str(r).strip().lower() for r in resolve_leads if str(r or "").strip()]
            kept: list[str] = []
            for ld in existing_leads:
                ld_low = ld.lower()
                if any(nd in ld_low for nd in needles):
                    leads_removed += 1
                else:
                    kept.append(ld)
            existing_leads = kept

        if add_leads:
            norm_existing = {re.sub(r"[^a-z0-9]+", " ", ld.lower()).strip() for ld in existing_leads}
            for ld in add_leads:
                clean_ld = re.sub(r"^[-*]\s*", "", str(ld or "").strip()).strip()
                if not clean_ld:
                    continue
                norm_ld = re.sub(r"[^a-z0-9]+", " ", clean_ld.lower()).strip()
                if norm_ld not in norm_existing:
                    existing_leads.append(clean_ld)
                    norm_existing.add(norm_ld)
                    leads_added += 1

        leads_block = "## Open Leads\n" + ("\n".join(f"- {ld}" for ld in existing_leads) if existing_leads else "- (No open leads)") + "\n\n"
        if m_leads:
            body = body[: m_leads.start()] + leads_block + body[m_leads.end() :]
        else:
            body = f"{body.rstrip()}\n\n{leads_block.rstrip()}\n"

    path.write_text(_render_markdown(fm, body.strip()), encoding="utf-8")
    _sync_fts_index(root).close()
    return {
        "rel_path": path.relative_to(sdir).as_posix(),
        "title": fm.get("title"),
        "status": fm.get("status"),
        "leads_added": leads_added,
        "leads_removed": leads_removed,
    }


@mcp.tool()
def delete_entry(
    scenario: str,
    path_or_name: str,
    category: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Delete a Cast, Lore, Thread, Chronicle, or GM Note Markdown card by relative path, slug, or character/card title."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    allowed_cats = ("cast", "lore", "threads", "chronicle", "gm-notes")
    allowed_dirs = {(sdir / sub).resolve() for sub in allowed_cats}

    cand = (sdir / path_or_name).resolve()
    target: Path | None = None
    if cand.exists() and cand.is_file() and cand.suffix == ".md" and cand.parent in allowed_dirs:
        target = cand
    else:
        search_cats = (category.strip().lower(),) if (category and category.strip().lower() in allowed_cats) else allowed_cats
        slug_cand = _slugify(Path(path_or_name).stem)
        for cat in search_cats:
            p = (sdir / cat / f"{slug_cand}.md").resolve()
            if p.exists() and p.parent in allowed_dirs:
                target = p
                break
        if target is None:
            needle = path_or_name.strip().lower()
            for cat in search_cats:
                cdir = sdir / cat
                if not cdir.exists():
                    continue
                for p in sorted(cdir.glob("*.md")):
                    fm, _ = _split_frontmatter(p.read_text(encoding="utf-8"))
                    title = str(fm.get("name") or fm.get("title") or "").strip().lower()
                    if needle and (p.stem.lower() == needle or title == needle):
                        target = p.resolve()
                        break
                if target is not None:
                    break

    if target is None or not target.is_relative_to(sdir.resolve()) or target.parent not in allowed_dirs:
        raise ValueError(
            f"Entry {path_or_name!r} not found in deletable folders (cast/, lore/, threads/, chronicle/, gm-notes/) of {sdir.name!r}."
        )

    rel_path = target.relative_to(sdir).as_posix()
    target.unlink()
    _sync_fts_index(root).close()
    git_res = _git_commit_quiet(root, f"[{sdir.name}] Delete {rel_path}")
    return {"ok": True, "scenario": sdir.name, "deleted": rel_path, "git": git_res}


@mcp.tool()
def set_cast_color(
    scenario: str,
    character: str,
    color: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Set or reset a character's dialogue color (`Sky`, `Amber`, `Rose`, `Mint`, `Violet`, `Teal`, `Terracotta`, `Periwinkle`, `Emerald`, `Slate`, any hex `#rrggbb`, or `'auto'`) without touching GM Secrets."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    cast_dir = (sdir / "cast").resolve()
    if not cast_dir.exists():
        raise ValueError(f"No cast directory in scenario {sdir.name!r}")

    clean_stem = Path(character).stem
    target: Path | None = None
    for cand_name in (clean_stem, _slugify(clean_stem)):
        cand = (cast_dir / f"{cand_name}.md").resolve()
        if cand.is_relative_to(cast_dir) and cand.exists():
            target = cand
            break
    if target is None:
        needle = character.strip().lower()
        for p in sorted(cast_dir.glob("*.md")):
            fm_p, _ = _split_frontmatter(p.read_text(encoding="utf-8"))
            nm = str(fm_p.get("name") or fm_p.get("title") or "").strip().lower()
            if needle and (nm == needle or needle in [str(a).lower() for a in (fm_p.get("aliases") or [])]):
                target = p.resolve()
                break
    if target is None:
        raise ValueError(f"Cast card not found for {character!r} in scenario {sdir.name!r}")

    raw = target.read_text(encoding="utf-8")
    fm, body = _split_frontmatter(raw)
    clean_color = (color or "").strip()
    if not clean_color or clean_color.lower() in ("auto", "reset", "default", "none"):
        fm.pop("color", None)
        fm.pop("dialogue_color", None)
        saved_color = None
    else:
        fm["color"] = clean_color
        fm.pop("dialogue_color", None)
        saved_color = clean_color

    target.write_text(_render_markdown(fm, body), encoding="utf-8")
    _sync_fts_index(root).close()
    return {
        "ok": True,
        "scenario": sdir.name,
        "slug": target.stem,
        "name": fm.get("name") or target.stem,
        "color": saved_color,
        "rel_path": target.relative_to(sdir).as_posix(),
    }


