"""Unit tests for CLI config validation, answer formatting, history previews, and repo hygiene."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from screen_qa_assistant.config import AppConfig, parse_args
from screen_qa_assistant.formatting import HistoryEntry, classify_answer_lines


class TestConfigAndFormatting(unittest.TestCase):
    def test_parse_args_defaults_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            caps = Path(tmp) / "caps"
            cfg = parse_args(
                [
                    "--model",
                    "gemini-4-neon-medium",
                    "--diff-threshold",
                    "5.0",
                    "--stable-seconds",
                    "2.2",
                    "--max-turns",
                    "15",
                    "--work-dir",
                    str(work),
                    "--captures-dir",
                    str(caps),
                    "--no-watch",
                    "--no-worker",
                    "--no-ignore-taskbar",
                    "--no-solve-on-start",
                ]
            )
            self.assertEqual(cfg.model, "gemini-4-neon-medium")
            self.assertEqual(cfg.diff_threshold, 5.0)
            self.assertEqual(cfg.stable_seconds, 2.2)
            self.assertEqual(cfg.max_turns, 15)
            self.assertEqual(cfg.work_dir, work.resolve())
            self.assertEqual(cfg.captures_dir, caps.resolve())
            self.assertFalse(cfg.auto_start_watch)
            self.assertFalse(cfg.auto_start_worker)
            self.assertFalse(cfg.ignore_taskbar)
            self.assertFalse(cfg.solve_on_start)

    def test_parse_args_respects_agy_executable_env(self) -> None:
        with patch.dict(os.environ, {"AGY_EXECUTABLE": "/opt/agy/bin/agy"}, clear=False):
            cfg = parse_args([])
            self.assertEqual(cfg.agy_path, Path("/opt/agy/bin/agy"))

    def test_app_config_validation_rejects_invalid_ranges(self) -> None:
        base = Path.cwd()
        with self.assertRaises(ValueError):
            AppConfig(work_dir=base, captures_dir=base / "captures", model="   ")
        with self.assertRaises(ValueError):
            AppConfig(work_dir=base, captures_dir=base / "captures", diff_threshold=0.0)
        with self.assertRaises(ValueError):
            AppConfig(work_dir=base, captures_dir=base / "captures", stable_seconds=0.01)
        with self.assertRaises(ValueError):
            AppConfig(work_dir=base, captures_dir=base / "captures", max_turns=0)
        with self.assertRaises(ValueError):
            AppConfig(work_dir=base, captures_dir=base / "captures", jpeg_quality=5)

    def test_history_entry_preview_title_cases(self) -> None:
        pending = HistoryEntry(timestamp="12:00:00", image_path=Path("a.jpg"), answer="")
        self.assertEqual(pending.preview_title(), "12:00:00  解题中...")

        solved = HistoryEntry(
            timestamp="12:01:00",
            image_path=Path("b.jpg"),
            answer="【核心答案】\n选 C（时间复杂度 O(n log n)）\n【解析步骤】\n略",
        )
        self.assertEqual(solved.preview_title(), "12:01:00  选 C（时间复杂度 O(n log n)）")

        status_only = HistoryEntry(
            timestamp="12:02:00",
            image_path=Path("c.jpg"),
            answer="【状态】当前屏幕未检测到明确题目。",
        )
        self.assertEqual(status_only.preview_title(), "12:02:00  当前屏幕未检测到明确题目。")

        long_line = HistoryEntry(
            timestamp="12:03:00",
            image_path=Path("d.jpg"),
            answer="【核心答案】\n" + "A" * 40,
        )
        title = long_line.preview_title(max_len=10)
        self.assertTrue(title.endswith("…"))
        self.assertEqual(title, "12:03:00  " + "A" * 10 + "…")

    def test_classify_answer_lines_tags_sections_and_code_blocks(self) -> None:
        sample = (
            "【状态】已识别 1 道题\n"
            "【核心答案】\n"
            "答案是 42\n"
            "【题干识别】\n"
            "求 6 × 7\n"
            "【解析步骤】\n"
            "```python\n"
            "print(6 * 7)\n"
            "```\n"
            "完成。\n"
        )
        tagged = classify_answer_lines(sample)
        tags = [tag for _line, tag in tagged]
        self.assertEqual(
            tags,
            [
                "status_line",
                "heading_answer",
                "answer_body",
                "heading_section",
                None,
                "heading_section",
                "code_block",
                "code_block",
                "code_block",
                None,
            ],
        )

    def test_repo_privacy_and_gitignore_guard(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        gitignore = (repo_root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("captures/", gitignore)

        forbidden_markers = [
            "C:" + "\\Users\\",
            "C:" + "\\Python314",
            "D:" + "\\反重力",
            "d:" + "\\反重力",
        ]
        checked_suffixes = {".py", ".bat", ".md", ".toml", ".yml", ".yaml", ".txt"}
        for path in repo_root.rglob("*"):
            if not path.is_file():
                continue
            rel_parts = set(path.relative_to(repo_root).parts)
            if rel_parts & {"captures", "__pycache__", ".venv", ".git", ".pytest_cache"}:
                continue
            if path.suffix.lower() not in checked_suffixes:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for marker in forbidden_markers:
                self.assertNotIn(
                    marker,
                    text,
                    msg=f"Hardcoded local path marker found in {path.relative_to(repo_root)}",
                )


if __name__ == "__main__":
    unittest.main()
