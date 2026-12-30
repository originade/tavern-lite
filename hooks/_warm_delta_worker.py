#!/usr/bin/env python3
"""
Worker invoked via `uv run` ONLY on genuine warm Narrator turns so the
PreInvocation hook reuses the exact `tavern_lite.sessions.build_warm_turn_delta`
engine (including YAML parsing, lorebook triggers, and craft packs) without
duplicating any logic.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

os.environ["TAVERN_HOOK_FAST_IMPORT"] = "1"

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from tavern_lite.continuity import build_clerk_window_packet  # noqa: E402
from tavern_lite.core import _parse_cli_args  # noqa: E402
from tavern_lite.sessions import build_warm_turn_delta  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--session-file", default=None)
    parser.add_argument("--swipe", action="store_true")
    parser.add_argument("--clerk", action="store_true")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--vault", default=None)
    args, unknown = parser.parse_known_args()

    cli_pass: list[str] = []
    if args.data_dir:
        cli_pass.extend(["--data-dir", args.data_dir])
    if args.vault:
        cli_pass.extend(["--vault", args.vault])
    if cli_pass:
        _parse_cli_args(cli_pass)

    if args.clerk:
        packet = build_clerk_window_packet(
            scenario=args.scenario,
            session_file=args.session_file,
            vault_path=args.vault,
        )
        print(json.dumps(packet, ensure_ascii=False))
        return

    delta = build_warm_turn_delta(
        scenario=args.scenario,
        session_file=args.session_file,
        include_gm_secrets=False,
        vault_path=args.vault,
        persist_cursor=False,
        for_pre_invocation=True,
        is_swipe=bool(args.swipe),
    )
    print(json.dumps(delta, ensure_ascii=False))


if __name__ == "__main__":
    main()
