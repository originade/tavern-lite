#!/usr/bin/env python3
"""
Tavern-Lite PostInvocation hook for 1-call / 2-call Narrator turns + monitoring.

When `tavern-narrator` emits `commit_narrator_turn` AND `send_message` in parallel
and both tool executions succeed cleanly, this hook returns
`{"terminationBehavior": "terminate"}` so the agent loop ends immediately without
spending a wasted follow-up call just to output "Done.".

Also logs structured monitoring telemetry (`<data_dir>/hook-monitor.jsonl`) whenever
a Narrator turn commits (or fails to terminate on a commit attempt), tracking:
- total LLM calls in the wake-up turn (`call_count`: 1 = true 1-call hit;
  2 = legitimate oracle/[recall] 2-call turn when `oracle_or_recall` is true!)
- whether `PreInvocation` injected `[TAVERN_WARM_DELTA_PAYLOAD]`
- whether the Narrator redundantly called `read_warm_turn` despite pre-injection.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

HOOKS_DIR = Path(__file__).resolve().parent
if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

from _hook_monitor import record_hook_event  # noqa: E402

WARM_DELTA_MARKER = "[TAVERN_WARM_DELTA]"
WARM_DELTA_PAYLOAD_MARKER = "[TAVERN_WARM_DELTA_PAYLOAD]"
CLERK_WINDOW_MARKER = "[TAVERN_CLERK_WINDOW]"
CLERK_WINDOW_PAYLOAD_MARKER = "[TAVERN_CLERK_WINDOW_PAYLOAD]"
ORACLE_OR_RECALL_TOOLS = {"fate_check", "roll_oracle", "roll_dice", "scene_check", "resolve_check", "search_vault", "get_entry"}


def _strip_quotes(val: Any) -> str:
    return str(val or "").strip().strip('"').strip("'")


def _is_injected_delta_content(content: str) -> bool:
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


def _step_has_error(step: dict[str, Any]) -> bool:
    if str(step.get("status") or "").upper() == "ERROR":
        return True
    if step.get("error"):
        return True
    return False


def _tool_names_in_pr(step: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for tc in step.get("tool_calls") or []:
        if not isinstance(tc, dict):
            continue
        nm = str(tc.get("name") or "")
        args = tc.get("args") or {}
        if nm == "call_mcp_tool" and isinstance(args, dict):
            tn = _strip_quotes(args.get("ToolName"))
            if tn:
                names.append(tn)
        elif nm:
            names.append(nm)
    return names


def _analyze_wakeup_turn(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Walk backwards across the current wake-up turn's PLANNER_RESPONSE/GENERIC steps
    and include the entire contiguous block of SYSTEM_MESSAGE/USER_INPUT steps that
    opened the turn (in any order: parent dispatch + PreInvocation injected delta +
    system notices).
    """
    start_idx = 0
    saw_non_sys = False
    for i in range(len(steps) - 1, -1, -1):
        t = steps[i].get("type")
        if t in ("SYSTEM_MESSAGE", "USER_INPUT"):
            if saw_non_sys:
                # Keep walking backwards through all contiguous SYSTEM_MESSAGE/USER_INPUT steps
                start_idx = i
                while start_idx > 0 and steps[start_idx - 1].get("type") in ("SYSTEM_MESSAGE", "USER_INPUT"):
                    start_idx -= 1
                break
        else:
            saw_non_sys = True

    turn_steps = steps[start_idx:]
    pre_injected = False
    call_count = 0
    called_read_warm = False
    called_read_clerk = False
    called_prepare = False
    used_oracle_or_recall: list[str] = []
    for st in turn_steps:
        t = st.get("type")
        if t == "SYSTEM_MESSAGE" and _is_injected_delta_content(str(st.get("content") or "")):
            pre_injected = True
        elif t == "PLANNER_RESPONSE":
            call_count += 1
            tns = _tool_names_in_pr(st)
            if "read_warm_turn" in tns:
                called_read_warm = True
            if "read_clerk_window" in tns:
                called_read_clerk = True
            if "prepare_turn_packet" in tns:
                called_prepare = True
            for tn in tns:
                if tn in ORACLE_OR_RECALL_TOOLS and tn not in used_oracle_or_recall:
                    used_oracle_or_recall.append(tn)

    return {
        "call_count": call_count,
        "pre_injected": pre_injected,
        "redundant_read_warm": pre_injected and (called_read_warm or called_read_clerk),
        "is_cold_start": called_prepare,
        "oracle_or_recall": used_oracle_or_recall,
    }


def _extract_commit_meta(results: list[dict[str, Any]]) -> tuple[str, str, int | None]:
    scenario = ""
    session = ""
    turn_num: int | None = None
    for res in results:
        content = str(res.get("content") or "")
        if '"turn_number"' not in content:
            continue
        m_num = re.search(r'"turn_number":\s*(\d+)', content)
        if m_num:
            turn_num = int(m_num.group(1))
        m_abs = re.search(r'"abs_path":\s*("(?:\\.|[^"\\])*")', content)
        if m_abs:
            try:
                p = Path(json.loads(m_abs.group(1)))
                session = p.name
                if p.parent.name == "sessions" and p.parent.parent.parent.name == "scenarios":
                    scenario = p.parent.parent.name
            except Exception:
                pass
        break
    return scenario, session, turn_num


def _extract_clerk_meta(results: list[dict[str, Any]]) -> tuple[str, int | None]:
    scenario = ""
    turn_num: int | None = None
    for res in results:
        content = str(res.get("content") or "")
        if '"last_clerk_turn"' not in content:
            continue
        m_num = re.search(r'"last_clerk_turn":\s*(\d+)', content)
        if m_num:
            turn_num = int(m_num.group(1))
        m_sc = re.search(r'"scenario":\s*"([^"]+)"', content)
        if m_sc:
            scenario = m_sc.group(1)
        break
    return scenario, turn_num


def _evaluate_post(
    transcript_path: Path, initial_num_steps: int, conv_id: str, t0: float
) -> bool:
    if not transcript_path.exists():
        return False

    try:
        raw_lines = transcript_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False

    steps: list[dict[str, Any]] = []
    for line in raw_lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                steps.append(obj)
        except json.JSONDecodeError:
            continue

    if not steps:
        return False

    # Never terminate the Parent GM conversation if it ever calls tools directly
    for st in steps:
        if st.get("type") == "PLANNER_RESPONSE":
            for tc in st.get("tool_calls") or []:
                if isinstance(tc, dict) and tc.get("name") == "invoke_subagent":
                    return False

    cur_steps = [
        s for s in steps
        if isinstance(s.get("step_index"), int) and s["step_index"] >= initial_num_steps
    ]
    if not cur_steps and initial_num_steps < len(steps):
        cur_steps = steps[initial_num_steps:]
    if not cur_steps:
        return False

    last_pr_pos = -1
    for i, st in enumerate(cur_steps):
        if st.get("type") == "PLANNER_RESPONSE":
            last_pr_pos = i
    if last_pr_pos < 0:
        return False

    pr = cur_steps[last_pr_pos]
    tns = _tool_names_in_pr(pr)
    has_commit = "commit_narrator_turn" in tns
    has_clerk_sync = "mark_clerk_synced" in tns
    has_send_msg = "send_message" in tns

    if not has_commit and not has_clerk_sync:
        return False

    results = cur_steps[last_pr_pos + 1 :]
    saw_commit_ok = False
    saw_clerk_ok = False
    saw_msg_ok = False
    had_error = False
    for res in results:
        if _step_has_error(res):
            had_error = True
            continue
        content = str(res.get("content") or "")
        if '"turn_number"' in content:
            saw_commit_ok = True
        if '"last_clerk_turn"' in content and '"turns_since_clerk": 0' in content:
            saw_clerk_ok = True
        if "Message sent to" in content:
            saw_msg_ok = True

    if has_clerk_sync and not has_commit:
        should_term = bool(has_clerk_sync and has_send_msg and len(results) >= 2 and saw_clerk_ok and saw_msg_ok and not had_error)
        wake = _analyze_wakeup_turn(steps)
        scenario, turn_num = _extract_clerk_meta(results)
        call_count = int(wake["call_count"] or 1)
        if should_term:
            outcome = "terminated_1call_clerk" if call_count == 1 else "terminated_2call_clerk"
        else:
            outcome = "error_not_terminated" if had_error else "continued_no_send_msg"
        record_hook_event(
            {
                "hook": "post",
                "conv_id": conv_id,
                "scenario": scenario,
                "turn_number": turn_num,
                "mode": "clerk_1call" if wake["pre_injected"] else "clerk_2call",
                "outcome": outcome,
                "call_count": call_count,
                "pre_injected": bool(wake["pre_injected"]),
                "redundant_read_warm": bool(wake["redundant_read_warm"]),
                "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
            }
        )
        return should_term

    should_term = bool(has_commit and has_send_msg and len(results) >= 2 and saw_commit_ok and saw_msg_ok and not had_error)

    wake = _analyze_wakeup_turn(steps)
    scenario, session, turn_num = _extract_commit_meta(results)
    call_count = int(wake["call_count"] or 1)
    extra_tools = wake["oracle_or_recall"]
    if should_term:
        if call_count == 1:
            outcome = "terminated_1call"
        elif call_count == 2 and wake["pre_injected"] and extra_tools and not wake["redundant_read_warm"]:
            outcome = "terminated_2call_oracle"
        elif call_count == 2:
            outcome = "terminated_2call"
        else:
            outcome = "terminated_multicall"
    else:
        outcome = "error_not_terminated" if had_error else "continued_no_send_msg"

    ev: dict[str, Any] = {
        "hook": "post",
        "conv_id": conv_id,
        "scenario": scenario,
        "session": session,
        "turn_number": turn_num,
        "mode": "cold_start" if wake["is_cold_start"] else ("warm_1call" if wake["pre_injected"] else "warm_2call"),
        "outcome": outcome,
        "call_count": call_count,
        "pre_injected": bool(wake["pre_injected"]),
        "redundant_read_warm": bool(wake["redundant_read_warm"]),
        "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
    }
    if extra_tools:
        ev["flags"] = extra_tools
    record_hook_event(ev)

    return should_term


def main() -> None:
    t0 = time.monotonic()
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        print("{}")
        return

    tpath = payload.get("transcriptPath")
    initial_num_steps = int(payload.get("initialNumSteps") or 0)
    conv_id = str(payload.get("conversationId") or "")[:8]
    if tpath and _evaluate_post(Path(str(tpath)), initial_num_steps, conv_id, t0):
        print(json.dumps({"terminationBehavior": "terminate"}))
    else:
        print("{}")


if __name__ == "__main__":
    main()
