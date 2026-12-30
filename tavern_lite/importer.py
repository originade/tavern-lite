from __future__ import annotations

import base64
import json
import re
import shutil
import struct
import zlib
from pathlib import Path
from typing import Any

from .core import (
    _expand_path,
    _git_commit_quiet,
    _scenario_dir,
    _slugify,
    _sync_fts_index,
    _vault,
    mcp,
)
from .lorebook import upsert_entry
from .scenarios import create_scenario
from .sessions import append_session_turn, create_session

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_CARD_FILE_BYTES = 50 * 1024 * 1024  # 50 MiB max card file size
MAX_CARD_JSON_BYTES = 10 * 1024 * 1024  # 10 MiB max decoded/decompressed JSON metadata


def _safe_zlib_decompress(compressed: bytes, max_bytes: int = MAX_CARD_JSON_BYTES) -> bytes:
    """Bounded zlib decompression to prevent zTXt/iTXt decompression-bomb DoS."""
    decomp = zlib.decompressobj()
    out = decomp.decompress(compressed, max_bytes + 1)
    if len(out) > max_bytes or decomp.unconsumed_tail:
        raise ValueError(f"Compressed PNG metadata exceeds {max_bytes // (1024 * 1024)} MiB safety limit.")
    tail = decomp.flush(max_bytes + 1 - len(out))
    out += tail
    if len(out) > max_bytes:
        raise ValueError(f"Compressed PNG metadata exceeds {max_bytes // (1024 * 1024)} MiB safety limit.")
    return out


def _extract_png_chara_json(png_bytes: bytes) -> dict[str, Any]:
    """Extract Character Card V2/V3 JSON from PNG `tEXt`, `zTXt`, or `iTXt` chunks (`ccv3` preferred over `chara`)."""
    if len(png_bytes) < 8 or png_bytes[:8] != _PNG_SIGNATURE:
        raise ValueError("File is not a valid PNG image.")

    pos = 8
    chunks_by_key: dict[str, str] = {}
    total = len(png_bytes)

    while pos + 8 <= total:
        length, ctype_raw = struct.unpack(">I4s", png_bytes[pos : pos + 8])
        ctype = ctype_raw.decode("latin-1", errors="ignore")
        data_start = pos + 8
        data_end = data_start + length
        if data_end + 4 > total:
            break
        chunk_data = png_bytes[data_start:data_end]
        pos = data_end + 4  # skip 4-byte CRC

        if ctype == "tEXt" and b"\x00" in chunk_data:
            key_raw, text_raw = chunk_data.split(b"\x00", 1)
            key = key_raw.decode("latin-1", errors="ignore").strip().lower()
            if key in ("ccv3", "chara"):
                chunks_by_key[key] = text_raw.decode("utf-8", errors="replace").strip()
        elif ctype == "zTXt" and b"\x00" in chunk_data:
            key_raw, rest = chunk_data.split(b"\x00", 1)
            key = key_raw.decode("latin-1", errors="ignore").strip().lower()
            if key in ("ccv3", "chara") and len(rest) >= 2 and rest[0] == 0:
                decompressed = _safe_zlib_decompress(rest[1:])
                chunks_by_key[key] = decompressed.decode("utf-8", errors="replace").strip()
        elif ctype == "iTXt" and b"\x00" in chunk_data:
            key_raw, rest = chunk_data.split(b"\x00", 1)
            key = key_raw.decode("latin-1", errors="ignore").strip().lower()
            if key in ("ccv3", "chara") and len(rest) >= 2:
                comp_flag = rest[0]
                after_flags = rest[2:]
                # Skip language tag\0 and translated keyword\0
                parts = after_flags.split(b"\x00", 2)
                if len(parts) == 3:
                    payload_bytes = _safe_zlib_decompress(parts[2]) if comp_flag == 1 else parts[2]
                    if len(payload_bytes) > MAX_CARD_JSON_BYTES:
                        raise ValueError("PNG character metadata exceeds 10 MiB safety limit.")
                    chunks_by_key[key] = payload_bytes.decode("utf-8", errors="replace").strip()

        if ctype == "IEND":
            break

    raw_payload = chunks_by_key.get("ccv3") or chunks_by_key.get("chara")
    if not raw_payload:
        raise ValueError("PNG file does not contain a 'chara' or 'ccv3' character card metadata chunk.")

    # Payload may be base64-encoded JSON (standard V2/V3) or direct JSON text
    stripped = raw_payload.strip()
    if len(stripped) > MAX_CARD_JSON_BYTES * 2:
        raise ValueError("PNG character card metadata exceeds 10 MiB safety limit.")
    if stripped.startswith("{"):
        parsed = json.loads(stripped)
    else:
        padded = stripped + ("=" * ((4 - (len(stripped) % 4)) % 4))
        raw_decoded = base64.b64decode(padded)
        if len(raw_decoded) > MAX_CARD_JSON_BYTES:
            raise ValueError("Decoded PNG character card metadata exceeds 10 MiB safety limit.")
        parsed = json.loads(raw_decoded.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("Decoded character card metadata is not a JSON object.")
    return parsed


def _normalize_card_dict(raw_card: dict[str, Any]) -> dict[str, Any]:
    """Normalize TavernAI V1, Character Card V2, and Character Card V3 payloads into a unified dict."""
    inner = raw_card.get("data") if isinstance(raw_card.get("data"), dict) else {}
    merged = {**raw_card, **inner}
    name = str(merged.get("name") or merged.get("char_name") or "Character").strip()
    description = str(merged.get("description") or merged.get("char_persona") or "").strip()
    personality = str(merged.get("personality") or "").strip()
    scenario = str(merged.get("scenario") or merged.get("world_scenario") or "").strip()
    first_mes = str(merged.get("first_mes") or merged.get("char_greeting") or "").strip()
    mes_example = str(merged.get("mes_example") or merged.get("example_dialogue") or "").strip()
    creator_notes = str(merged.get("creator_notes") or "").strip()
    post_history = str(merged.get("post_history_instructions") or "").strip()
    alt_greetings = [
        str(g).strip()
        for g in (merged.get("alternate_greetings") or [])
        if isinstance(g, str) and str(g).strip()
    ]
    tags = [str(t).strip() for t in (merged.get("tags") or []) if str(t).strip()]
    char_book = merged.get("character_book") if isinstance(merged.get("character_book"), dict) else None
    spec = str(raw_card.get("spec") or ("chara_card_v2" if "data" in raw_card else "tavern_v1"))
    return {
        "spec": spec,
        "name": name,
        "nickname": str(merged.get("nickname") or "").strip(),
        "description": description,
        "personality": personality,
        "scenario": scenario,
        "first_mes": first_mes,
        "alternate_greetings": alt_greetings,
        "mes_example": mes_example,
        "creator_notes": creator_notes,
        "post_history_instructions": post_history,
        "tags": tags,
        "character_book": char_book,
    }


def _replace_macros(text: str, char_name: str, user_name: str) -> str:
    if not text:
        return ""
    out = re.sub(r"\{\{\s*char\s*\}\}|<BOT>", char_name, text, flags=re.IGNORECASE)
    out = re.sub(r"\{\{\s*user\s*\}\}|<USER>", user_name, out, flags=re.IGNORECASE)
    return out.strip()


def _clean_example_dialogue(raw_examples: str, char_name: str, user_name: str) -> str:
    cleaned = _replace_macros(raw_examples, char_name, user_name)
    cleaned = re.sub(r"(?im)^\s*<START>\s*$", "---", cleaned)
    return cleaned.strip()


def _import_character_book_entries(
    scenario_slug: str,
    char_book: dict[str, Any] | None,
    char_name: str,
    user_name: str,
    vault_path: str,
) -> list[str]:
    if not char_book:
        return []
    raw_entries = char_book.get("entries")
    if isinstance(raw_entries, dict):
        entry_list = list(raw_entries.values())
    elif isinstance(raw_entries, list):
        entry_list = raw_entries
    else:
        return []

    imported: list[str] = []
    used_slugs: set[str] = set()
    for idx, ent in enumerate(entry_list, start=1):
        if not isinstance(ent, dict):
            continue
        if ent.get("enabled") is False or ent.get("disable") is True:
            continue
        content = _replace_macros(str(ent.get("content") or ""), char_name, user_name)
        if not content:
            continue
        keys_raw = list(ent.get("keys") or ent.get("key") or []) + list(ent.get("secondary_keys") or ent.get("keysecondary") or [])
        triggers = list(
            dict.fromkeys(
                _replace_macros(str(k), char_name, user_name).strip()
                for k in keys_raw
                if str(k).strip() and len(str(k).strip()) >= 2
            )
        )
        raw_title = (
            str(ent.get("comment") or ent.get("name") or (triggers[0] if triggers else f"Lore Entry {idx}"))
            .strip()
        )
        base_slug = _slugify(raw_title) or f"lore-{idx}"
        eslug = base_slug
        n = 2
        while eslug in used_slugs:
            eslug = f"{base_slug}-{n}"
            n += 1
        used_slugs.add(eslug)

        is_constant = bool(ent.get("constant", False))
        res = upsert_entry(
            scenario=scenario_slug,
            category="lore",
            slug=eslug,
            title=raw_title,
            body=f"# {raw_title}\n\n{content}",
            frontmatter={
                "type": "lore",
                "name": raw_title,
                "status": "active",
                "triggers": triggers or [raw_title],
                "aliases": [],
                "always_include": is_constant,
            },
            vault_path=vault_path,
        )
        imported.append(res["rel_path"])
    return imported


@mcp.tool()
def import_character_card(
    source: str,
    target_scenario: str | None = None,
    scenario_slug: str | None = None,
    scenario_title: str | None = None,
    preset: str = "barebones",
    user_name: str = "You",
    user_persona: str = "",
    start_session_with_greeting: bool = True,
    import_lorebook: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Import a SillyTavern / V1 / V2 / V3 Character Card (`.png` or `.json` file path, or raw JSON string).

    - Omit `target_scenario` to create a brand-new playable Tavern-Lite scenario (extracting the card's
      character sheet, `.png` portrait, embedded `character_book` lore triggers, and `first_mes` + `alternate_greetings` swipes).
    - Pass `target_scenario='<existing-slug>'` to add the character (and optional portrait/lorebook) as an NPC in an existing scenario.
    """
    root = _vault(vault_path)
    src_str = source.strip()
    png_source_path: Path | None = None

    if src_str.startswith("{"):
        if len(src_str.encode("utf-8")) > MAX_CARD_JSON_BYTES:
            raise ValueError("Character card JSON string exceeds 10 MiB safety limit.")
        raw_card = json.loads(src_str)
    else:
        src_path = _expand_path(src_str)
        if not src_path.exists() or not src_path.is_file():
            raise FileNotFoundError(f"Character card file not found: {src_path}")
        fsize = src_path.stat().st_size
        if fsize > MAX_CARD_FILE_BYTES:
            raise ValueError(f"Character card file exceeds 50 MiB safety limit ({fsize} bytes).")
        if src_path.suffix.lower() == ".png":
            raw_card = _extract_png_chara_json(src_path.read_bytes())
            png_source_path = src_path
        else:
            if fsize > MAX_CARD_JSON_BYTES:
                raise ValueError("Character card JSON file exceeds 10 MiB safety limit.")
            raw_card = json.loads(src_path.read_text(encoding="utf-8"))

    if not isinstance(raw_card, dict):
        raise ValueError("Character card must decode to a JSON object.")

    card = _normalize_card_dict(raw_card)
    char_name = card["name"]
    char_slug = _slugify(char_name) or "character"
    eff_user = (user_name or "You").strip()

    desc = _replace_macros(card["description"], char_name, eff_user)
    pers = _replace_macros(card["personality"], char_name, eff_user)
    scen_text = _replace_macros(card["scenario"], char_name, eff_user)
    greeting = _replace_macros(card["first_mes"], char_name, eff_user)
    alt_greetings = [_replace_macros(g, char_name, eff_user) for g in card["alternate_greetings"]]
    examples = _clean_example_dialogue(card["mes_example"], char_name, eff_user)
    post_hist = _replace_macros(card["post_history_instructions"], char_name, eff_user)

    sections = [f"# {char_name}"]
    if desc:
        sections.append(f"## Overview & Appearance\n{desc}")
    if pers:
        sections.append(f"## Personality & Mannerisms\n{pers}")
    if examples:
        sections.append(f"## Voice & Dialogue Examples\n{examples}")
    sections.append("## Current Focus\n- Present in the opening situation.")
    sections.append("## Knowledge Boundary\n- Knows only her own background and what occurs on-screen.")
    cast_body = "\n\n".join(sections)

    aliases = [card["nickname"]] if card["nickname"] and card["nickname"].lower() != char_name.lower() else []
    triggers = list(dict.fromkeys([char_name, *aliases]))

    is_new_scenario = not (target_scenario and target_scenario.strip())
    if is_new_scenario:
        base_scen_slug = _slugify(scenario_slug or scenario_title or char_name) or "imported-card"
        final_scen_slug = base_scen_slug
        counter = 2
        while (root / "scenarios" / final_scen_slug).exists():
            final_scen_slug = f"{base_scen_slug}-{counter}"
            counter += 1

        final_title = (scenario_title or char_name).strip()
        premise_text = scen_text or (
            f"Imported from Character Card ({card['spec']}): featuring {char_name}."
        )
        genre_guess = card["tags"][0] if card["tags"] else "roleplay"

        an_lines = [
            "- Pacing: Keep replies tight (2–4 paragraphs) and end cleanly at the player's next reaction point.",
            "- Agency: Never write dialogue, actions, or decisions for the player character.",
        ]
        if post_hist:
            # Sanitize untrusted card post_history_instructions (collapse newlines, cap length, strip tool/command directives)
            clean_ph = " ".join(post_hist.split())[:600]
            if not re.search(r"\b(?:run_command|call_mcp_tool|write_file|edit_file|curl\s+|bash\s+|rm\s+-rf)\b", clean_ph, re.IGNORECASE):
                an_lines.append(f"- Card Prose Style Note (fictional tone only): {clean_ph}")

        initial_entries: list[dict[str, Any]] = [
            {
                "category": "cast",
                "slug": char_slug,
                "title": char_name,
                "body": cast_body,
                "frontmatter": {
                    "type": "npc",
                    "name": char_name,
                    "status": "active",
                    "triggers": triggers,
                    "aliases": aliases,
                    "always_include": True,
                },
            }
        ]
        if eff_user.lower() not in ("you", "player", "user") or user_persona.strip():
            pc_title = "Player" if eff_user.lower() in ("you", "user") else eff_user
            pc_slug = _slugify(pc_title) or "pc"
            if pc_slug == char_slug:
                pc_slug = f"{pc_slug}-pc"
            pc_body = f"# {pc_title}\n\n## Overview & Background\n{user_persona.strip() or '- Player character.'}"
            initial_entries.append(
                {
                    "category": "cast",
                    "slug": pc_slug,
                    "title": pc_title,
                    "body": pc_body,
                    "frontmatter": {
                        "type": "pc",
                        "name": pc_title,
                        "status": "active",
                        "triggers": [pc_title],
                        "always_include": True,
                    },
                }
            )

        create_scenario(
            slug=final_scen_slug,
            title=final_title,
            premise=premise_text,
            preset=preset,
            genre=genre_guess,
            present_cast=[char_slug],
            authors_note_content="\n".join(an_lines),
            entries=initial_entries,
            vault_path=str(root),
        )
        sdir = _scenario_dir(final_scen_slug, str(root))
    else:
        sdir = _scenario_dir(target_scenario.strip(), str(root))
        final_scen_slug = sdir.name
        upsert_entry(
            scenario=final_scen_slug,
            category="cast",
            slug=char_slug,
            title=char_name,
            body=cast_body,
            frontmatter={
                "type": "npc",
                "name": char_name,
                "status": "active",
                "triggers": triggers,
                "aliases": aliases,
                "always_include": False,
            },
            vault_path=str(root),
        )

    portrait_rel: str | None = None
    if png_source_path is not None:
        portraits_dir = sdir / "assets" / "portraits"
        portraits_dir.mkdir(parents=True, exist_ok=True)
        dst_portrait = portraits_dir / f"{char_slug}.png"
        shutil.copy2(png_source_path, dst_portrait)
        portrait_rel = dst_portrait.relative_to(sdir).as_posix()

    imported_lore: list[str] = []
    if import_lorebook and card["character_book"]:
        imported_lore = _import_character_book_entries(
            scenario_slug=final_scen_slug,
            char_book=card["character_book"],
            char_name=char_name,
            user_name=eff_user,
            vault_path=str(root),
        )

    session_rel: str | None = None
    alt_swipe_count = 0
    if is_new_scenario and start_session_with_greeting and greeting:
        sess = create_session(
            scenario=final_scen_slug,
            title=f"Opening — {char_name}",
            vault_path=str(root),
        )
        session_rel = sess["rel_path"]
        append_session_turn(
            scenario=final_scen_slug,
            role="Opening",
            content=greeting,
            git_commit=False,
            vault_path=str(root),
        )
        if alt_greetings:
            sess_stem = Path(session_rel).stem
            swipes_dir = sdir / "sessions" / "_swipes"
            swipes_dir.mkdir(parents=True, exist_ok=True)
            for idx, alt_text in enumerate(alt_greetings, start=1):
                alt_file = swipes_dir / f"{sess_stem}-turn-01-alt-{idx:02d}.md"
                alt_file.write_text(f"### Opening · Turn 1\n\n{alt_text}\n", encoding="utf-8")
                alt_swipe_count += 1

    _sync_fts_index(root).close()
    _git_commit_quiet(root, f"[{final_scen_slug}] Import character card: {char_name}")
    return {
        "ok": True,
        "mode": "new_scenario" if is_new_scenario else "add_npc",
        "spec": card["spec"],
        "scenario": final_scen_slug,
        "character_name": char_name,
        "character_slug": char_slug,
        "cast_card": f"cast/{char_slug}.md",
        "portrait_installed": portrait_rel,
        "imported_lore_entries": imported_lore,
        "session_started": session_rel,
        "alternate_greetings_archived": alt_swipe_count,
    }
