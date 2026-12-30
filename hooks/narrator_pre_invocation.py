#!/usr/bin/env python3
"""
Tavern-Lite PreInvocation hook for true 1-call warm Narrator turns.

Verified Antigravity subagent wakeup lifecycle:
- On a warm `send_message` wakeup to an idle subagent, `PreInvocation` fires
  with `invocationNum == 0` BEFORE the newly queued `SYSTEM_MESSAGE` is flushed
  to `transcript.jsonl` on disk (so `transcript.jsonl` still ends at the
  previous turn's final `GENERIC` / `PLANNER_RESPONSE` step).
- On Call #2+ within the same wakeup (e.g. after `fate_check` / `roll_oracle`),
  `invocationNum` is `>= 1`.
- On a brand-new cold subagent (`invoke_subagent`), `transcript.jsonl` has 0
  lines at `invocationNum == 0`.

Fast-path (~10-20ms, stdlib-only):
1. `invocationNum != 0` -> exit `{}` immediately.
2. `transcriptPath` missing, empty (cold start), or doesn't contain
   `"prepare_turn_packet"` -> exit `{}` immediately.
3. Verify an actual `PLANNER_RESPONSE` tool call to `prepare_turn_packet` exists
   in the transcript (so parent/OOC chats that merely mention the tool name in
   text never match) and extract the active `scenario` slug.

Warm-turn path (only on warmed `tavern-narrator` turns 2..N at `invocationNum == 0`):
- Runs `_warm_delta_worker.py` via `uv run` (reusing `build_warm_turn_delta`
  with `persist_cursor=False` so failed/retried calls never lose deltas, and
  auto-detecting `/swipe` via `swipe_pending` or `len(all_turns) < last_idx`).
- Injects `[TAVERN_WARM_DELTA_PAYLOAD]` as a `systemMessage` step right before
  Call #1 so the Narrator skips `read_warm_turn` and commits in 1 LLM call
  (or 2 calls when `authors-note.md` calls for a mid-scene oracle / `[recall]`).
- Logs structured telemetry to `<data_dir>/hook-monitor.jsonl`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

HOOKS_DIR = Path(__file__).resolve().parent
if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

from _hook_monitor import record_hook_event, resolve_data_dir  # noqa: E402

WARM_DELTA_MARKER = "[TAVERN_WARM_DELTA]"
WARM_DELTA_PAYLOAD_MARKER = "[TAVERN_WARM_DELTA_PAYLOAD]"
CLERK_WINDOW_MARKER = "[TAVERN_CLERK_WINDOW]"
CLERK_WINDOW_PAYLOAD_MARKER = "[TAVERN_CLERK_WINDOW_PAYLOAD]"

_TAG_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("warm_turn", re.compile(r"\[TAVERN_WARM_TURN:([a-z0-9][a-z0-9_-]*)\]", re.IGNORECASE)),
    ("warm_swipe", re.compile(r"\[TAVERN_WARM_SWIPE:([a-z0-9][a-z0-9_-]*)\]", re.IGNORECASE)),
    ("warm_turn", re.compile(r"\bWarm\s+Turn\b[^\n]*?\bfor\s+[`'\"]?([a-z0-9][a-z0-9_-]*)[`'\"]?", re.IGNORECASE)),
    ("warm_swipe", re.compile(r"\bWarm\s+/swipe\b[^\n]*?\bfor\s+[`'\"]?([a-z0-9][a-z0-9_-]*)[`'\"]?", re.IGNORECASE)),
]

_CLERK_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\[TAVERN_CLERK_SYNC:([a-z0-9][a-z0-9_-]*)\]", re.IGNORECASE),
    re.compile(r"\bAudit\s+unreviewed\s+turns\s+for\s+scenario\s+[`'\"]?([a-z0-9][a-z0-9_-]*)[`'\"]?", re.IGNORECASE),
]

_MAIN_CHAT_SCENARIO_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\[BIND_STORY:([a-z0-9][a-z0-9_-]*)\]", re.IGNORECASE),
    re.compile(r"/(?:turn|swipe|scene-break)\s+\(([a-z0-9][a-z0-9_-]*)\)", re.IGNORECASE),
    re.compile(r"/(?:start-session|end-session)\s+([a-z0-9][a-z0-9_-]*)", re.IGNORECASE),
    re.compile(r"\[POV_SNAP:([a-z0-9][a-z0-9_-]*):", re.IGNORECASE),
]


def _read_story_title_fast(vault_dir: Path, slug: str) -> str | None:
    scen_md = vault_dir / "scenarios" / slug / "scenario.md"
    if not scen_md.exists():
        return None
    try:
        head = scen_md.read_text(encoding="utf-8", errors="ignore")[:1200]
        m = re.search(r"(?m)^title:\s*(.+)$", head)
        if m:
            return _strip_quotes(m.group(1)) or slug
    except OSError:
        pass
    return slug


def _track_main_chat_context(payload: dict[str, Any]) -> None:
    """Fast stdlib-only tracker (<2ms): records active main conversationId & explicit scenario bindings in config.json."""
    try:
        full_cid = str(payload.get("conversationId") or "").strip()
        if not full_cid:
            return
        last_input = str(payload.get("lastUserInput") or "")
        if (
            "[TAVERN_WARM_" in last_input
            or "[TAVERN_CLERK_" in last_input
            or "prepare_turn_packet" in last_input
        ):
            return

        data_dir = resolve_data_dir()
        cfg_path = data_dir / "config.json"
        cfg: dict[str, Any] = {}
        if cfg_path.exists():
            try:
                loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg = loaded
            except (OSError, json.JSONDecodeError):
                cfg = {}

        changed = False
        if cfg.get("last_active_conversation_id") != full_cid:
            cfg["last_active_conversation_id"] = full_cid
            changed = True

        matched_slug: str | None = None
        is_explicit_bind = "[BIND_STORY:" in last_input
        for pat in _MAIN_CHAT_SCENARIO_PATTERNS:
            m = pat.search(last_input)
            if m:
                matched_slug = m.group(1).strip().lower()
                break

        story_title: str | None = None
        if matched_slug:
            raw_vp = os.environ.get("TAVERN_VAULT_PATH", "").strip() or str(cfg.get("vault_path") or "").strip()
            vault_dir = Path(os.path.expandvars(raw_vp)).expanduser() if raw_vp else (data_dir / "vault")
            story_title = _read_story_title_fast(vault_dir, matched_slug)
            if story_title:
                if cfg.get("last_active_scenario") != matched_slug:
                    cfg["last_active_scenario"] = matched_slug
                    changed = True
                bindings = dict(cfg.get("chat_bindings") or {}) if isinstance(cfg.get("chat_bindings"), dict) else {}
                cur_bind = bindings.get(full_cid) if isinstance(bindings.get(full_cid), dict) else {}
                if cur_bind.get("scenario") != matched_slug or cur_bind.get("title") != story_title:
                    bindings[full_cid] = {
                        "scenario": matched_slug,
                        "title": story_title,
                        "updated_at": datetime.now().isoformat(timespec="seconds"),
                    }
                    cfg["chat_bindings"] = bindings
                    changed = True

        if changed:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

        if story_title and (is_explicit_bind or bool(cfg.get("auto_rename_chat", True))):
            ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
            csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
            if ls_addr and csrf and re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\]):\d{1,5}", ls_addr, re.IGNORECASE):
                req = urllib.request.Request(
                    f"http://{ls_addr}/product.v1.ConversationService/UpdateConversation",
                    data=json.dumps({"conversationId": full_cid, "annotations": {"title": story_title}}).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Connect-Protocol-Version": "1",
                        "x-antigravity-csrf-token": csrf,
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=1.2):
                    pass
    except Exception:
        pass


def _strip_quotes(val: Any) -> str:
    return str(val or "").strip().strip('"').strip("'")


def _is_injected_delta_content(content: str) -> bool:
    """True ONLY for a PreInvocation-injected delta/clerk step, never a parent send_message quoting the tag."""
    if not content:
        return False
    if "[Message] timestamp=" in content and "sender=" in content:
        return False
    return (
        WARM_DELTA_PAYLOAD_MARKER in content
        or CLERK_WINDOW_PAYLOAD_MARKER in content
        or content.lstrip().startswith(f"{WARM_DELTA_MARKER}\nOVERRIDE")
        or content.lstrip().startswith(f"{CLERK_WINDOW_MARKER}\nOVERRIDE")
    )


def _find_uv() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    exe_names = ("uv.exe", "uv") if os.name == "nt" else ("uv",)
    search_dirs = [
        Path.home() / ".local" / "bin",
        Path.home() / ".cargo" / "bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ]
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        search_dirs.append(Path(local_app_data) / "Programs" / "uv")
        search_dirs.append(Path(local_app_data) / "Microsoft" / "WinGet" / "Links")
    for d in search_dirs:
        for exe in exe_names:
            cand = d / exe
            if cand.exists() and os.access(cand, os.X_OK):
                return str(cand)
    return None


def _parse_warm_dispatch(content: str) -> tuple[str | None, str | None]:
    if not content or _is_injected_delta_content(content):
        return None, None
    for mode, pat in _TAG_PATTERNS:
        m = pat.search(content)
        if m:
            return mode, m.group(1).strip().lower()
    return None, None


def _parse_clerk_dispatch(content: str) -> str | None:
    if not content or _is_injected_delta_content(content):
        return None
    for pat in _CLERK_PATTERNS:
        m = pat.search(content)
        if m:
            return m.group(1).strip().lower()
    return None


def _extract_scenario_from_tool_args(args: Any) -> str | None:
    if not isinstance(args, dict):
        return None
    inner = args.get("Arguments")
    if isinstance(inner, dict):
        sc = _strip_quotes(inner.get("scenario"))
        return sc.lower() if sc else None
    if isinstance(inner, str):
        m = re.search(r'"scenario"\s*:\s*"([a-z0-9][a-z0-9_-]*)"', inner, re.IGNORECASE)
        if m:
            return m.group(1).lower()
    sc_top = _strip_quotes(args.get("scenario"))
    return sc_top.lower() if sc_top else None


def _inspect_transcript(transcript_path: Path) -> tuple[bool, str | None, str | None]:
    """
    Returns (is_warm_narrator, mode_hint, scenario_slug).
    Works both when the wakeup SYSTEM_MESSAGE is not yet flushed to disk (live
    Antigravity subagent wakeup) and when it is already present on disk (tests).
    """
    if not transcript_path.exists():
        return False, None, None

    try:
        if transcript_path.stat().st_size == 0:
            return False, None, None
        raw = transcript_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False, None, None

    # Fast pre-filter: must be either a warmed tavern-narrator or a tavern-clerk subagent
    has_prepare_kw = "prepare_turn_packet" in raw
    has_clerk_kw = (
        "TAVERN_CLERK_SYNC" in raw
        or "read_clerk_window" in raw
        or "mark_clerk_synced" in raw
        or "Audit unreviewed turns for scenario" in raw
    )
    if not has_prepare_kw and not has_clerk_kw:
        return False, None, None

    steps: list[dict[str, Any]] = []
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                steps.append(obj)
        except json.JSONDecodeError:
            continue

    if not steps:
        return False, None, None

    # Idempotency guard: if trailing SYSTEM_MESSAGE steps already include an injected delta/clerk payload, skip
    for st in reversed(steps[-6:]):
        if st.get("type") != "SYSTEM_MESSAGE":
            break
        if _is_injected_delta_content(str(st.get("content") or "")):
            return False, None, None

    # Scan PLANNER_RESPONSE tool calls once to classify subagent vs Parent GM safely
    saw_prepare_call = False
    saw_clerk_call = False
    saw_parent_subagent_call = False
    for st in steps:
        if st.get("type") != "PLANNER_RESPONSE":
            continue
        for tc in st.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            nm = tc.get("name")
            if nm == "invoke_subagent":
                saw_parent_subagent_call = True
            elif nm == "call_mcp_tool":
                tn = _strip_quotes((tc.get("args") or {}).get("ToolName"))
                if tn == "prepare_turn_packet":
                    saw_prepare_call = True
                elif tn in ("read_clerk_window", "mark_clerk_synced"):
                    saw_clerk_call = True

    if saw_parent_subagent_call:
        return False, None, None

    # Branch A: Tavern-Clerk (fresh invoke_subagent dispatch OR warm send_message reuse)
    if not saw_prepare_call and has_clerk_kw:
        for st in reversed(steps[-6:]):
            if st.get("type") not in ("SYSTEM_MESSAGE", "USER_INPUT"):
                break
            c_slug = _parse_clerk_dispatch(str(st.get("content") or ""))
            if c_slug:
                return True, "clerk_sync", c_slug

        if saw_clerk_call:
            for st in reversed(steps):
                if st.get("type") == "PLANNER_RESPONSE":
                    for tc in reversed(st.get("tool_calls") or []):
                        if not isinstance(tc, dict) or tc.get("name") != "call_mcp_tool":
                            continue
                        args = tc.get("args") or {}
                        tn = _strip_quotes(args.get("ToolName"))
                        if tn in ("mark_clerk_synced", "read_clerk_window", "update_npc_state"):
                            sc = _extract_scenario_from_tool_args(args)
                            if sc:
                                return True, "clerk_sync", sc

    if not saw_prepare_call:
        return False, None, None

    # 1. Check trailing SYSTEM_MESSAGE steps if already flushed
    for st in reversed(steps[-6:]):
        if st.get("type") != "SYSTEM_MESSAGE":
            break
        mode, slug = _parse_warm_dispatch(str(st.get("content") or ""))
        if mode and slug:
            return True, mode, slug

    # 2. Live Antigravity subagent wakeup: incoming SYSTEM_MESSAGE is still in memory,
    #    so extract scenario slug from the Narrator's prior tool calls / commit results.
    for st in reversed(steps):
        t = st.get("type")
        if t == "GENERIC":
            c = str(st.get("content") or "")
            m_abs = re.search(r'"abs_path":\s*"[^"]*?/scenarios/([a-z0-9][a-z0-9_-]*)/sessions/', c, re.IGNORECASE)
            if m_abs:
                return True, "warm_turn", m_abs.group(1).lower()
        elif t == "PLANNER_RESPONSE":
            for tc in reversed(st.get("tool_calls") or []):
                if not isinstance(tc, dict) or tc.get("name") != "call_mcp_tool":
                    continue
                args = tc.get("args") or {}
                tn = _strip_quotes(args.get("ToolName"))
                if tn in ("commit_narrator_turn", "read_warm_turn", "prepare_turn_packet", "append_session_turn"):
                    sc = _extract_scenario_from_tool_args(args)
                    if sc:
                        return True, "warm_turn", sc

    return False, None, None


def _venv_python_candidates(plugin_root: Path) -> list[Path]:
    if os.name == "nt":
        return [
            plugin_root / ".venv" / "Scripts" / "python.exe",
            plugin_root / ".venv" / "bin" / "python",
        ]
    return [
        plugin_root / ".venv" / "bin" / "python",
        plugin_root / ".venv" / "Scripts" / "python.exe",
    ]


def _ensure_plugin_venv_python() -> str | None:
    """
    Return `$PLUGIN_ROOT/.venv` Python directly (~25ms startup instead of ~600ms `uv run --with`),
    lazily bootstrapping `.venv` once via `uv` if missing on a fresh install.
    """
    plugin_root = HOOKS_DIR.parent
    for cand in _venv_python_candidates(plugin_root):
        if cand.exists() and os.access(cand, os.X_OK):
            return str(cand)

    uv_bin = _find_uv()
    req_file = plugin_root / "requirements.txt"
    if uv_bin and req_file.exists():
        try:
            subprocess.run(
                [uv_bin, "venv", str(plugin_root / ".venv"), "--python", ">=3.11", "--quiet"],
                capture_output=True,
                timeout=6.0,
                check=True,
            )
            venv_py = next((c for c in _venv_python_candidates(plugin_root) if c.exists()), None)
            if venv_py is not None:
                subprocess.run(
                    [uv_bin, "pip", "install", "--python", str(venv_py), "--quiet", "-r", str(req_file)],
                    capture_output=True,
                    timeout=12.0,
                    check=True,
                )
                if venv_py.exists() and os.access(venv_py, os.X_OK):
                    return str(venv_py)
        except Exception:
            pass
    return None


def _build_delta_via_worker(scenario: str, is_swipe: bool, data_dir: Path, is_clerk: bool = False) -> dict[str, Any]:
    worker = HOOKS_DIR / "_warm_delta_worker.py"
    venv_py = _ensure_plugin_venv_python()
    if venv_py:
        cmd = [
            venv_py,
            str(worker),
            "--scenario",
            scenario,
            "--data-dir",
            str(data_dir),
        ]
    else:
        uv_bin = _find_uv()
        if not uv_bin:
            raise RuntimeError("Neither plugin .venv nor uv binary found")
        cmd = [
            uv_bin,
            "run",
            "--quiet",
            "--no-project",
            "--python",
            ">=3.11",
            "--with",
            "mcp>=1.6.0",
            "--with",
            "pyyaml>=6.0.2",
            "python",
            str(worker),
            "--scenario",
            scenario,
            "--data-dir",
            str(data_dir),
        ]
    if is_swipe:
        cmd.append("--swipe")
    if is_clerk:
        cmd.append("--clerk")

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=6.0,
        check=False,
    )
    if proc.returncode != 0:
        err_snip = (proc.stderr or proc.stdout or "").strip()[:300]
        raise RuntimeError(f"worker exit {proc.returncode}: {err_snip}")
    out_text = (proc.stdout or "").strip()
    if not out_text:
        raise RuntimeError("worker produced empty output")
    return json.loads(out_text)


def main() -> None:
    t0 = time.monotonic()
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        print("{}")
        return

    # Verified via live subagent trace: invocationNum resets to 0 on every subagent
    # send_message wakeup, and is >= 1 on Call #2+ within that wakeup.
    try:
        inv_num = int(payload.get("invocationNum", -1))
    except (TypeError, ValueError):
        inv_num = -1
    if inv_num != 0:
        print("{}")
        return

    tpath_raw = payload.get("transcriptPath")
    if not tpath_raw:
        print("{}")
        return

    is_warm, mode_hint, scenario = _inspect_transcript(Path(str(tpath_raw)))
    if not is_warm or not scenario:
        _track_main_chat_context(payload)
        print("{}")
        return

    conv_id = str(payload.get("conversationId") or "")[:8]
    data_dir = resolve_data_dir()

    is_clerk = mode_hint == "clerk_sync"
    try:
        delta = _build_delta_via_worker(
            scenario=scenario,
            is_swipe=(mode_hint == "warm_swipe"),
            data_dir=data_dir,
            is_clerk=is_clerk,
        )
    except Exception as exc:
        latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
        record_hook_event(
            {
                "hook": "pre",
                "conv_id": conv_id,
                "scenario": scenario,
                "mode": mode_hint or "warm_turn",
                "outcome": "error",
                "invocation_num": inv_num,
                "latency_ms": latency_ms,
                "error": str(exc)[:240],
            }
        )
        print("{}")
        return

    latency_ms = round((time.monotonic() - t0) * 1000.0, 1)

    if is_clerk:
        clerk_json = json.dumps(delta, ensure_ascii=False, indent=2)
        injected_msg = (
            f"{CLERK_WINDOW_PAYLOAD_MARKER}\n"
            f"{CLERK_WINDOW_MARKER}\n"
            f"OVERRIDE (1-CALL CLERK FAST PATH): The clerk audit window for `{scenario}` is ALREADY pre-loaded below "
            "by Tavern-Lite's PreInvocation hook. **SKIP `read_clerk_window` completely**. Audit ON-SCREEN witnesses only "
            "(always pass `\"enforce_witness\": true` on any `update_npc_state`, never mutate `offscreen_cast`), and emit "
            "`mark_clerk_synced` AND `send_message` (to the parent `sender=...` with your 1-line neutral receipt) "
            "IN PARALLEL in THIS single response.\n"
            f"```json\n{clerk_json}\n```"
        )
        record_hook_event(
            {
                "hook": "pre",
                "conv_id": conv_id,
                "scenario": scenario,
                "session": str(delta.get("session") or ""),
                "turn_number": delta.get("latest_turn"),
                "mode": "clerk_sync",
                "outcome": "injected_clerk",
                "invocation_num": inv_num,
                "latency_ms": latency_ms,
                "delta_bytes": len(clerk_json.encode("utf-8")),
            }
        )
        out = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": injected_msg,
                    }
                }
            ]
        }
        print(json.dumps(out, ensure_ascii=False))
        return

    effective_mode = "warm_swipe" if (mode_hint == "warm_swipe" or delta.get("is_swipe")) else "warm_turn"

    if delta.get("needs_cold_start"):
        record_hook_event(
            {
                "hook": "pre",
                "conv_id": conv_id,
                "scenario": scenario,
                "mode": effective_mode,
                "outcome": "skipped_cold_cursor",
                "invocation_num": inv_num,
                "latency_ms": latency_ms,
                "error": str(delta.get("reason") or "")[:160],
            }
        )
        print("{}")
        return

    delta_json = json.dumps(delta, ensure_ascii=False, indent=2)
    injected_msg = (
        f"{WARM_DELTA_PAYLOAD_MARKER}\n"
        f"{WARM_DELTA_MARKER}\n"
        f"OVERRIDE (1-CALL FAST PATH): The warm delta for `{scenario}` ({effective_mode}) is ALREADY pre-loaded below "
        "by Tavern-Lite's PreInvocation hook. Even if the parent message mentions `read_warm_turn`, "
        "**SKIP `read_warm_turn` and `prepare_turn_packet` completely**. Use this delta directly: unless a mid-scene "
        "oracle roll (`fate_check`/`roll_oracle`) or `[recall]` vault lookup (`search_vault`) is needed first, "
        "proceed straight to drafting 2-4 crisp paragraphs + calling `commit_narrator_turn` AND `send_message` "
        "(compact neutral metadata using `next_turn_number` and `clerk_due_after_commit`) IN PARALLEL in THIS single response.\n"
        f"```json\n{delta_json}\n```"
    )

    flags: list[str] = []
    if effective_mode == "warm_swipe":
        flags.append("swipe")
    if delta.get("edited_previous_narrator_turn"):
        flags.append("edited_prev")
    if delta.get("updated_authors_note") is not None:
        flags.append("authors_note")
    if delta.get("updated_world_state") is not None:
        flags.append("world_state")
    if delta.get("updated_craft_modules") is not None:
        flags.append("craft_modules")
    if delta.get("new_hud_rolls"):
        flags.append("hud_rolls")

    record_hook_event(
        {
            "hook": "pre",
            "conv_id": conv_id,
            "scenario": scenario,
            "session": str(delta.get("session") or ""),
            "turn_number": delta.get("next_turn_number"),
            "mode": effective_mode,
            "outcome": "injected",
            "invocation_num": inv_num,
            "latency_ms": latency_ms,
            "delta_bytes": len(delta_json.encode("utf-8")),
            "new_turns": len(delta.get("new_turns") or []),
            "new_lore": len(delta.get("new_triggered_lore") or []),
            "flags": flags,
        }
    )

    out = {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": injected_msg,
                }
            }
        ]
    }
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
