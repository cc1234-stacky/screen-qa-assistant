"""Unit tests for monitor metadata, geometry helpers, cropping, and capture pruning."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from PIL import Image

from screen_qa_assistant.monitors import (
    MonitorInfo,
    capture_monitor,
    compute_crop_bbox,
    compute_window_geometry,
    get_default_pair,
    save_capture,
    sort_raw_monitors,
)


class TestMonitors(unittest.TestCase):
    def test_monitor_info_dimensions_and_labels(self) -> None:
        mon = MonitorInfo(
            index=1,
            device=r"\\.\DISPLAY1",
            is_primary=True,
            rect=(0, 0, 1920, 1080),
            work_rect=(0, 0, 1920, 1040),
        )
        self.assertEqual(mon.width, 1920)
        self.assertEqual(mon.height, 1080)
        self.assertEqual(mon.work_width, 1920)
        self.assertEqual(mon.work_height, 1040)
        self.assertIn("主屏", mon.label)
        self.assertIn("1920×1080", mon.label)

    def test_sort_raw_monitors_primary_first_then_left_to_right(self) -> None:
        raw = [
            (False, (1920, 0, 3840, 1080), (1920, 0, 3840, 1040), "DISP_RIGHT"),
            (False, (-1920, 0, 0, 1080), (-1920, 0, 0, 1040), "DISP_LEFT"),
            (True, (0, 0, 1920, 1080), (0, 0, 1920, 1040), "DISP_PRIMARY"),
        ]
        ordered = sort_raw_monitors(raw)
        self.assertEqual([m.device for m in ordered], ["DISP_PRIMARY", "DISP_LEFT", "DISP_RIGHT"])
        self.assertEqual([m.index for m in ordered], [1, 2, 3])
        self.assertIn("副屏", ordered[1].label)

    def test_get_default_pair_single_dual_and_empty(self) -> None:
        with self.assertRaises(RuntimeError):
            get_default_pair([])

        m1 = MonitorInfo(1, "D1", True, (0, 0, 1920, 1080), (0, 0, 1920, 1040))
        cap, disp, has_sec = get_default_pair([m1])
        self.assertEqual(cap, m1)
        self.assertEqual(disp, m1)
        self.assertFalse(has_sec)

        m2 = MonitorInfo(2, "D2", False, (-1920, 0, 0, 1080), (-1920, 0, 0, 1040))
        cap2, disp2, has_sec2 = get_default_pair([m2, m1])
        self.assertEqual(cap2, m1)
        self.assertEqual(disp2, m2)
        self.assertTrue(has_sec2)

    def test_compute_crop_bbox_normal_and_clamped(self) -> None:
        self.assertEqual(compute_crop_bbox((0, 0, 1000, 500), (0.1, 0.2, 0.1, 0.2)), (100, 100, 900, 400))
        # Percentages above 0.45 are clamped safely so bbox never inverts.
        bbox = compute_crop_bbox((0, 0, 1000, 500), (0.8, 0.8, 0.8, 0.8))
        self.assertEqual(bbox, (450, 225, 550, 275))

    def test_capture_monitor_converts_rgba_to_rgb(self) -> None:
        mon = MonitorInfo(1, "D1", True, (0, 0, 200, 100), (0, 0, 200, 96))
        captured_args: dict[str, object] = {}

        def fake_grab(*, bbox, all_screens):
            captured_args["bbox"] = bbox
            captured_args["all_screens"] = all_screens
            return Image.new("RGBA", (200, 100), (10, 20, 30, 255))

        img = capture_monitor(mon, grab_fn=fake_grab)
        self.assertEqual(img.mode, "RGB")
        self.assertEqual(captured_args["bbox"], (0, 0, 200, 100))
        self.assertTrue(captured_args["all_screens"])

    def test_save_capture_downscales_wide_image_and_prunes_oldest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = Path(tmp) / "captures"
            wide = Image.new("RGB", (3840, 2160), (100, 120, 140))

            paths = [
                save_capture(wide, save_dir, max_width=1920, max_keep=3, jpeg_quality=85)
                for _ in range(5)
            ]

            remaining = sorted(save_dir.glob("*.jpg"))
            self.assertEqual(len(remaining), 3)
            self.assertTrue(paths[-1].exists())

            with Image.open(paths[-1]) as saved:
                self.assertEqual(saved.size, (1920, 1080))
                self.assertEqual(saved.format, "JPEG")

    def test_save_capture_handles_same_millisecond_collision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = Path(tmp)
            img = Image.new("RGB", (100, 60), (50, 50, 50))
            p1 = save_capture(img, save_dir, max_keep=10)
            p2 = save_capture(img, save_dir, max_keep=10)
            self.assertNotEqual(p1, p2)
            self.assertTrue(p1.exists())
            self.assertTrue(p2.exists())

    def test_compute_window_geometry_supports_negative_secondary_coords(self) -> None:
        # Secondary display positioned to the left of primary monitor.
        x, y, w, h = compute_window_geometry((-1920, 0, 0, 1040), width_ratio=0.92, height_ratio=0.92)
        self.assertEqual(w, round(1920 * 0.92))
        self.assertEqual(h, round(1040 * 0.92))
        self.assertLess(x, 0)
        self.assertGreaterEqual(x, -1920)
        self.assertGreaterEqual(y, 0)


if __name__ == "__main__":
    unittest.main()
