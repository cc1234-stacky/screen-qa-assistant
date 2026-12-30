"""Lightweight frame-change and stability debouncer for automatic screen solving."""

from __future__ import annotations

import time
from typing import Optional

import numpy as np
from PIL import Image


class ChangeDetector:
    """Detects meaningful screen changes and triggers once the image remains stable."""

    def __init__(
        self,
        diff_threshold: float = 3.5,
        stable_threshold: float = 0.6,
        stable_seconds: float = 1.5,
        ignore_taskbar: bool = True,
        solve_on_start: bool = True,
    ) -> None:
        self.diff_threshold = float(diff_threshold)
        self.stable_threshold = float(stable_threshold)
        self.stable_seconds = float(stable_seconds)
        self.ignore_taskbar = bool(ignore_taskbar)
        self.solve_on_start = bool(solve_on_start)

        self._last_solved_fp: Optional[np.ndarray] = None
        self._prev_fp: Optional[np.ndarray] = None
        self._pending_since: Optional[float] = None
        self._initialized: bool = False

    def _to_fingerprint(self, img: Image.Image) -> np.ndarray:
        gray = img.convert("L").resize((160, 90), Image.Resampling.BILINEAR)
        arr = np.asarray(gray, dtype=np.float32)
        if self.ignore_taskbar:
            # Exclude bottom 6% so taskbar clock/tray ticks do not trigger solves.
            cutoff = max(1, int(round(arr.shape[0] * 0.94)))
            arr = arr[:cutoff, :]
        return arr

    @staticmethod
    def _diff_score(a: np.ndarray, b: np.ndarray) -> float:
        if a.shape != b.shape:
            return 100.0
        abs_diff = np.abs(a - b)
        changed_pct = float(np.mean(abs_diff > 12.0) * 100.0)
        mad = float(np.mean(abs_diff))
        score = 0.65 * changed_pct + 0.35 * (mad / 2.55)
        return max(0.0, min(100.0, score))

    def set_ignore_taskbar(self, value: bool) -> None:
        value = bool(value)
        if value != self.ignore_taskbar:
            self.ignore_taskbar = value
            # Fingerprint height changes, so reset cached references cleanly.
            self.reset()

    def mark_solved(self, img: Image.Image) -> None:
        """Record img as the latest solved baseline so auto-watch does not re-trigger it."""
        fp = self._to_fingerprint(img)
        self._initialized = True
        self._last_solved_fp = fp
        self._prev_fp = fp
        self._pending_since = None

    def reset(self, solve_on_start: Optional[bool] = None) -> None:
        """Clear cached fingerprints and timers."""
        if solve_on_start is not None:
            self.solve_on_start = bool(solve_on_start)
        self._last_solved_fp = None
        self._prev_fp = None
        self._pending_since = None
        self._initialized = False

    def feed(self, img: Image.Image, now: Optional[float] = None) -> tuple[str, float]:
        """Process a captured frame and return (state, diff_vs_solved).

        States:
          - INIT: first frame captured as baseline (when solve_on_start is False)
          - IDLE: matches last solved frame within diff_threshold
          - CHANGING: differs from baseline and still moving between frames
          - STABILIZING: differs from baseline and holding steady, awaiting stable_seconds
          - TRIGGER: held steady long enough; baseline updated automatically
        """
        ts = time.monotonic() if now is None else float(now)
        fp = self._to_fingerprint(img)

        if not self._initialized:
            self._initialized = True
            self._prev_fp = fp
            if self.solve_on_start:
                self._last_solved_fp = None
                self._pending_since = ts
                return ("STABILIZING", 100.0)
            self._last_solved_fp = fp
            self._pending_since = None
            return ("INIT", 0.0)

        diff_vs_solved = (
            100.0
            if self._last_solved_fp is None
            else self._diff_score(fp, self._last_solved_fp)
        )
        diff_vs_prev = 0.0 if self._prev_fp is None else self._diff_score(fp, self._prev_fp)
        self._prev_fp = fp

        if diff_vs_solved < self.diff_threshold:
            self._pending_since = None
            return ("IDLE", diff_vs_solved)

        if diff_vs_prev > self.stable_threshold:
            self._pending_since = ts
            return ("CHANGING", diff_vs_solved)

        if self._pending_since is None:
            self._pending_since = ts
            return ("STABILIZING", diff_vs_solved)

        if ts - self._pending_since >= self.stable_seconds:
            self._last_solved_fp = fp
            self._pending_since = None
            return ("TRIGGER", diff_vs_solved)

        return ("STABILIZING", diff_vs_solved)
