"""Unit tests for ChangeDetector frame-change and stability state machine."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from PIL import Image, ImageDraw

from screen_qa_assistant.detector import ChangeDetector


def _make_frame(bg: int = 20, box: tuple[int, int, int, int] | None = None, fill: int = 240) -> Image.Image:
    img = Image.new("RGB", (320, 180), (bg, bg, bg))
    if box is not None:
        draw = ImageDraw.Draw(img)
        draw.rectangle(box, fill=(fill, fill, fill))
    return img


class TestChangeDetector(unittest.TestCase):
    def test_solve_on_start_false_uses_first_frame_as_baseline(self) -> None:
        det = ChangeDetector(diff_threshold=3.5, stable_seconds=1.5, solve_on_start=False)
        frame = _make_frame(bg=30)

        state, score = det.feed(frame, now=10.0)
        self.assertEqual(state, "INIT")
        self.assertEqual(score, 0.0)

        state2, score2 = det.feed(frame, now=12.0)
        self.assertEqual(state2, "IDLE")
        self.assertLess(score2, 0.5)

    def test_solve_on_start_true_triggers_after_stable_seconds(self) -> None:
        det = ChangeDetector(diff_threshold=3.5, stable_seconds=1.5, solve_on_start=True)
        frame = _make_frame(bg=40)

        state0, score0 = det.feed(frame, now=0.0)
        self.assertEqual(state0, "STABILIZING")
        self.assertEqual(score0, 100.0)

        state1, _ = det.feed(frame, now=1.0)
        self.assertEqual(state1, "STABILIZING")

        state2, _ = det.feed(frame, now=1.6)
        self.assertEqual(state2, "TRIGGER")

        # After triggering, the same frame becomes IDLE.
        state3, score3 = det.feed(frame, now=3.0)
        self.assertEqual(state3, "IDLE")
        self.assertLess(score3, 0.1)

    def test_changing_resets_stability_timer_then_triggers(self) -> None:
        det = ChangeDetector(diff_threshold=3.5, stable_seconds=1.5, solve_on_start=False)
        base = _make_frame(bg=20)
        frame_a = _make_frame(bg=20, box=(20, 20, 180, 120), fill=230)
        frame_b = _make_frame(bg=20, box=(120, 20, 300, 150), fill=240)

        self.assertEqual(det.feed(base, now=0.0)[0], "INIT")
        self.assertEqual(det.feed(frame_a, now=1.0)[0], "CHANGING")
        self.assertEqual(det.feed(frame_a, now=2.0)[0], "STABILIZING")
        # Scene changes again before stable_seconds completes -> resets timer.
        self.assertEqual(det.feed(frame_b, now=2.4)[0], "CHANGING")
        self.assertEqual(det.feed(frame_b, now=3.5)[0], "STABILIZING")
        self.assertEqual(det.feed(frame_b, now=4.0)[0], "TRIGGER")

    def test_taskbar_region_changes_ignored_when_enabled(self) -> None:
        det = ChangeDetector(
            diff_threshold=2.0, stable_seconds=1.0, ignore_taskbar=True, solve_on_start=False
        )
        base = _make_frame(bg=20)
        # Bottom 5% strip (y in [172, 180)) is inside the ignored bottom 6% taskbar zone.
        taskbar_tick = _make_frame(bg=20, box=(0, 172, 320, 180), fill=255)

        self.assertEqual(det.feed(base, now=0.0)[0], "INIT")
        state, score = det.feed(taskbar_tick, now=1.0)
        self.assertEqual(state, "IDLE")
        self.assertLess(score, 0.5)

    def test_taskbar_region_changes_detected_when_disabled(self) -> None:
        det = ChangeDetector(
            diff_threshold=2.0, stable_seconds=1.0, ignore_taskbar=False, solve_on_start=False
        )
        base = _make_frame(bg=20)
        taskbar_tick = _make_frame(bg=20, box=(0, 170, 320, 180), fill=255)

        self.assertEqual(det.feed(base, now=0.0)[0], "INIT")
        state, score = det.feed(taskbar_tick, now=1.0)
        self.assertEqual(state, "CHANGING")
        self.assertGreaterEqual(score, 2.0)

    def test_mark_solved_suppresses_retrigger(self) -> None:
        det = ChangeDetector(diff_threshold=3.5, stable_seconds=1.0, solve_on_start=True)
        frame = _make_frame(bg=50, box=(40, 40, 260, 140), fill=220)

        det.mark_solved(frame)
        state, score = det.feed(frame, now=5.0)
        self.assertEqual(state, "IDLE")
        self.assertEqual(score, 0.0)

    def test_set_ignore_taskbar_resets_internal_state(self) -> None:
        det = ChangeDetector(ignore_taskbar=True, solve_on_start=False)
        frame = _make_frame(bg=30)
        self.assertEqual(det.feed(frame, now=0.0)[0], "INIT")

        det.set_ignore_taskbar(False)
        # After toggling, fingerprint shape changes so detector resets cleanly.
        self.assertEqual(det.feed(frame, now=1.0)[0], "INIT")


if __name__ == "__main__":
    unittest.main()
