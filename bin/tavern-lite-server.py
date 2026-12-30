#!/usr/bin/env python3
"""Cross-platform launcher for the Tavern-Lite MCP server (macOS, Linux, Windows)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = ROOT / ".venv"
VENV_PY = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REQ_FILE = ROOT / "requirements.txt"


def ensure_venv() -> None:
    if VENV_PY.exists():
        return
    uv = shutil.which("uv")
    if uv:
        subprocess.run([uv, "venv", str(VENV_DIR), "--quiet"], check=True, stdout=sys.stderr)
        subprocess.run(
            [uv, "pip", "install", "--python", str(VENV_PY), "--quiet", "-r", str(REQ_FILE)],
            check=True,
            stdout=sys.stderr,
        )
    else:
        subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)], check=True, stdout=sys.stderr)
        subprocess.run(
            [str(VENV_PY), "-m", "pip", "install", "--quiet", "-r", str(REQ_FILE)],
            check=True,
            stdout=sys.stderr,
        )


def main() -> None:
    ensure_venv()
    cmd = [str(VENV_PY), str(ROOT / "server.py"), *sys.argv[1:]]
    if os.name == "nt":
        raise SystemExit(subprocess.call(cmd))
    os.execv(str(VENV_PY), cmd)


if __name__ == "__main__":
    main()
