"""Backward-compatible root launcher for Screen Q&A Assistant."""

from __future__ import annotations

from pathlib import Path
import sys


def _bootstrap_src_path() -> None:
    src_dir = Path(__file__).resolve().parent / "src"
    if src_dir.is_dir() and str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))


if __name__ == "__main__":
    _bootstrap_src_path()
    from screen_qa_assistant.app import main

    main()
