"""Configuration model and CLI argument parsing for Screen Q&A Assistant."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Optional, Sequence

from .agy_worker import AVAILABLE_MODELS


def default_work_dir() -> Path:
    """Resolve the default working directory (project root when run from source)."""
    pkg_dir = Path(__file__).resolve().parent
    # When running from <repo>/src/screen_qa_assistant, default to <repo>.
    if pkg_dir.parent.name == "src":
        return pkg_dir.parent.parent
    return Path.cwd()


@dataclass(frozen=True)
class AppConfig:
    """Validated runtime settings for DualScreenSolverApp."""

    work_dir: Path
    captures_dir: Path
    model: str = AVAILABLE_MODELS[0][0]
    diff_threshold: float = 3.5
    stable_threshold: float = 0.6
    stable_seconds: float = 1.5
    watch_interval_s: float = 0.55
    ignore_taskbar: bool = True
    solve_on_start: bool = True
    auto_start_worker: bool = True
    auto_start_watch: bool = True
    max_turns: int = 10
    max_capture_width: int = 1920
    max_keep_captures: int = 30
    jpeg_quality: int = 92
    agy_path: Optional[Path] = None

    def __post_init__(self) -> None:
        if not self.model or not self.model.strip():
            raise ValueError("model must be a non-empty string")
        if not (0.1 <= self.diff_threshold <= 100.0):
            raise ValueError("diff_threshold must be between 0.1 and 100.0")
        if not (0.0 <= self.stable_threshold <= 100.0):
            raise ValueError("stable_threshold must be between 0.0 and 100.0")
        if not (0.1 <= self.stable_seconds <= 30.0):
            raise ValueError("stable_seconds must be between 0.1 and 30.0")
        if not (0.1 <= self.watch_interval_s <= 10.0):
            raise ValueError("watch_interval_s must be between 0.1 and 10.0")
        if self.max_turns < 1:
            raise ValueError("max_turns must be >= 1")
        if self.max_capture_width < 0:
            raise ValueError("max_capture_width must be >= 0")
        if self.max_keep_captures < 0:
            raise ValueError("max_keep_captures must be >= 0")
        if not (10 <= self.jpeg_quality <= 100):
            raise ValueError("jpeg_quality must be between 10 and 100")

    @classmethod
    def default(cls, work_dir: Optional[Path] = None) -> "AppConfig":
        base = Path(work_dir).resolve() if work_dir is not None else default_work_dir()
        env_agy = os.environ.get("AGY_EXECUTABLE", "").strip()
        return cls(
            work_dir=base,
            captures_dir=base / "captures",
            agy_path=Path(env_agy) if env_agy else None,
        )


def build_arg_parser() -> argparse.ArgumentParser:
    """Create the command-line parser for the desktop application."""
    preset_ids = ", ".join(model_id for model_id, _ in AVAILABLE_MODELS)
    parser = argparse.ArgumentParser(
        prog="screen-qa-assistant",
        description=(
            "Dual-monitor automatic screen Q&A assistant: silently captures Monitor 1 "
            "on stable frame changes and streams structured answers on Monitor 2."
        ),
    )
    parser.add_argument(
        "--model",
        default=AVAILABLE_MODELS[0][0],
        help=f"Antigravity model ID (presets: {preset_ids}).",
    )
    parser.add_argument(
        "--diff-threshold",
        type=float,
        default=3.5,
        help="Frame change percentage threshold required to trigger solving (default: 3.5).",
    )
    parser.add_argument(
        "--stable-seconds",
        type=float,
        default=1.5,
        help="Seconds the frame must remain steady before capturing (default: 1.5).",
    )
    parser.add_argument(
        "--watch-interval",
        type=float,
        default=0.55,
        help="Polling interval in seconds for background change detection (default: 0.55).",
    )
    parser.add_argument(
        "--max-turns",
        type=int,
        default=10,
        help="Automatic worker session rotation threshold in turns (default: 10).",
    )
    parser.add_argument(
        "--max-keep-captures",
        type=int,
        default=30,
        help="Maximum number of local screenshots to retain (default: 30; 0 keeps all).",
    )
    parser.add_argument(
        "--captures-dir",
        type=Path,
        default=None,
        help="Directory for temporary local screenshots (default: <work-dir>/captures).",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="Working directory passed to the Antigravity CLI subprocess.",
    )
    parser.add_argument(
        "--agy-path",
        type=Path,
        default=None,
        help="Explicit path to agy.exe (overrides AGY_EXECUTABLE and PATH).",
    )
    parser.add_argument(
        "--no-watch",
        action="store_true",
        help="Start with automatic screen watching paused (manual capture still works).",
    )
    parser.add_argument(
        "--no-worker",
        action="store_true",
        help="Do not pre-warm the Antigravity CLI worker on startup.",
    )
    parser.add_argument(
        "--no-ignore-taskbar",
        action="store_true",
        help="Include the bottom 6%% taskbar region in change detection.",
    )
    parser.add_argument(
        "--no-solve-on-start",
        action="store_true",
        help="Use the first frame as baseline instead of solving immediately at launch.",
    )
    return parser


def parse_args(argv: Optional[Sequence[str]] = None) -> AppConfig:
    """Parse CLI arguments into a validated AppConfig."""
    parser = build_arg_parser()
    ns = parser.parse_args(argv)

    base = ns.work_dir.resolve() if ns.work_dir is not None else default_work_dir()
    captures_dir = ns.captures_dir.resolve() if ns.captures_dir is not None else (base / "captures")

    agy_path = ns.agy_path
    if agy_path is None:
        env_agy = os.environ.get("AGY_EXECUTABLE", "").strip()
        if env_agy:
            agy_path = Path(env_agy)

    return AppConfig(
        work_dir=base,
        captures_dir=captures_dir,
        model=ns.model.strip(),
        diff_threshold=ns.diff_threshold,
        stable_seconds=ns.stable_seconds,
        watch_interval_s=ns.watch_interval,
        ignore_taskbar=not ns.no_ignore_taskbar,
        solve_on_start=not ns.no_solve_on_start,
        auto_start_worker=not ns.no_worker,
        auto_start_watch=not ns.no_watch,
        max_turns=ns.max_turns,
        max_keep_captures=ns.max_keep_captures,
        agy_path=agy_path,
    )
