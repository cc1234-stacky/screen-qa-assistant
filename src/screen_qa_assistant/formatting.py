"""Pure formatting helpers and history data structures for the answer viewer."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Optional


_IGNORED_PREVIEW_LINES = {"【核心答案】", "【题干识别】", "【解析步骤】", "```"}


@dataclass
class HistoryEntry:
    """Represents a single captured screenshot and its streamed or completed answer."""

    timestamp: str
    image_path: Path
    answer: str = ""
    duration_s: Optional[float] = None
    status: str = "解题中"

    def preview_title(self, max_len: int = 22) -> str:
        """Build a compact single-line label for the sidebar history listbox."""
        text = self.answer.strip()
        if not text:
            return f"{self.timestamp}  解题中..."
        for line in text.splitlines():
            clean = line.strip()
            if not clean or clean in _IGNORED_PREVIEW_LINES:
                continue
            clean = re.sub(r"^【状态】\s*", "", clean)
            if len(clean) > max_len:
                clean = clean[:max_len] + "…"
            return f"{self.timestamp}  {clean}"
        return f"{self.timestamp}  已完成"


def classify_answer_lines(content: str) -> list[tuple[str, Optional[str]]]:
    """Classify answer text lines into (raw_line, style_tag) pairs for rich rendering.

    Supported tags:
      - ``heading_answer``: ``【核心答案】`` heading
      - ``answer_body``: non-empty lines under ``【核心答案】``
      - ``heading_section``: ``【题干识别】`` / ``【解析步骤】`` headings
      - ``status_line``: ``【状态】`` notices
      - ``code_block``: fenced Markdown code blocks
      - ``None``: normal body text
    """
    classified: list[tuple[str, Optional[str]]] = []
    in_code = False
    in_core_answer = False

    for raw_line in content.splitlines(keepends=True):
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            classified.append((raw_line, "code_block"))
            in_code = not in_code
            continue
        if in_code:
            classified.append((raw_line, "code_block"))
            continue

        if stripped.startswith("【核心答案】"):
            in_core_answer = True
            classified.append((raw_line, "heading_answer"))
        elif stripped.startswith("【题干识别】") or stripped.startswith("【解析步骤】"):
            in_core_answer = False
            classified.append((raw_line, "heading_section"))
        elif stripped.startswith("【状态】"):
            in_core_answer = False
            classified.append((raw_line, "status_line"))
        elif in_core_answer and stripped:
            classified.append((raw_line, "answer_body"))
        else:
            classified.append((raw_line, None))

    return classified
