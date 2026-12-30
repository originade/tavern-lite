#!/usr/bin/env python3
"""Bundle modular `ui/src/*` sources into single-file `ui/app.html` for the MCP App resource."""

from __future__ import annotations

from pathlib import Path

UI_DIR = Path(__file__).resolve().parent
SRC_DIR = UI_DIR / "src"
OUT_FILE = UI_DIR / "app.html"


def build() -> Path:
    parts = sorted(p for p in SRC_DIR.iterdir() if p.is_file() and not p.name.startswith("."))
    if not parts:
        raise RuntimeError(f"No UI source files found in {SRC_DIR}")
    combined = "".join(p.read_text(encoding="utf-8") for p in parts)
    OUT_FILE.write_text(combined, encoding="utf-8")
    return OUT_FILE


if __name__ == "__main__":
    out = build()
    print(f"Built {out} ({len(out.read_text(encoding='utf-8').splitlines())} lines)")
