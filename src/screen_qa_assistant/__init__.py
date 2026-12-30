"""Dual-monitor automatic screen Q&A assistant powered by Antigravity CLI."""

from __future__ import annotations

from .agy_worker import AVAILABLE_MODELS, AgyWorker, find_agy_executable
from .config import AppConfig, build_arg_parser, parse_args
from .detector import ChangeDetector
from .formatting import HistoryEntry, classify_answer_lines
from .monitors import MonitorInfo, get_default_pair

__version__ = "0.2.0"

__all__ = [
    "AVAILABLE_MODELS",
    "AgyWorker",
    "AppConfig",
    "ChangeDetector",
    "HistoryEntry",
    "MonitorInfo",
    "__version__",
    "build_arg_parser",
    "classify_answer_lines",
    "find_agy_executable",
    "get_default_pair",
    "parse_args",
]
