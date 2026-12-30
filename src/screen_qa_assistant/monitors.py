"""DPI-aware multi-monitor enumeration, silent screen capture, and window placement."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
from typing import Callable, Iterable, Optional

from PIL import Image, ImageGrab

try:
    import win32api  # type: ignore[import-untyped]
    import win32con  # type: ignore[import-untyped]
    import win32gui  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - non-Windows CI environments
    win32api = None
    win32con = None
    win32gui = None


def enable_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness on Windows before creating any Tk root window."""
    if os.name != "nt":
        return

    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (HANDLE)-4
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass

    try:
        shcore = ctypes.windll.shcore
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        shcore.SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass

    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


@dataclass(frozen=True)
class MonitorInfo:
    """Metadata describing a physical Windows display in virtual-screen coordinates."""

    index: int
    device: str
    is_primary: bool
    rect: tuple[int, int, int, int]       # (left, top, right, bottom)
    work_rect: tuple[int, int, int, int]  # (left, top, right, bottom) excluding taskbar

    @property
    def width(self) -> int:
        return self.rect[2] - self.rect[0]

    @property
    def height(self) -> int:
        return self.rect[3] - self.rect[1]

    @property
    def work_width(self) -> int:
        return self.work_rect[2] - self.work_rect[0]

    @property
    def work_height(self) -> int:
        return self.work_rect[3] - self.work_rect[1]

    @property
    def label(self) -> str:
        role = "主屏" if self.is_primary else "副屏"
        return f"屏幕 {self.index} ({role} {self.width}×{self.height})"


def sort_raw_monitors(
    raw_items: Iterable[
        tuple[bool, tuple[int, int, int, int], tuple[int, int, int, int], str]
    ],
) -> list[MonitorInfo]:
    """Order monitors with primary first, then left-to-right, top-to-bottom."""
    ordered = sorted(
        raw_items,
        key=lambda item: (0 if item[0] else 1, item[1][0], item[1][1]),
    )
    return [
        MonitorInfo(
            index=i,
            device=device,
            is_primary=is_primary,
            rect=rect,
            work_rect=work_rect,
        )
        for i, (is_primary, rect, work_rect, device) in enumerate(ordered, start=1)
    ]


def list_monitors() -> list[MonitorInfo]:
    """Enumerate all attached Windows displays, primary first then left-to-right."""
    if win32api is None or win32con is None:
        raise RuntimeError("多显示器枚举需要 Windows 环境的 pywin32 依赖。")

    raw_items = []
    for handle, _hdc, _rect in win32api.EnumDisplayMonitors():
        info = win32api.GetMonitorInfo(handle)
        is_primary = bool(info.get("Flags", 0) & win32con.MONITORINFOF_PRIMARY)
        rect = tuple(int(v) for v in info["Monitor"])
        work_rect = tuple(int(v) for v in info["Work"])
        device = str(info.get("Device", ""))
        raw_items.append((is_primary, rect, work_rect, device))

    return sort_raw_monitors(raw_items)


def get_default_pair(monitors: Iterable[MonitorInfo]) -> tuple[MonitorInfo, MonitorInfo, bool]:
    """Return (capture_monitor, display_monitor, has_secondary)."""
    items = list(monitors)
    if not items:
        raise RuntimeError("未检测到任何可用显示器。")

    if len(items) == 1:
        return items[0], items[0], False

    capture_mon = next((m for m in items if m.is_primary), items[0])
    display_mon = next((m for m in items if m.device != capture_mon.device), items[1])
    return capture_mon, display_mon, True


def compute_crop_bbox(
    rect: tuple[int, int, int, int],
    crop_pct: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
) -> tuple[int, int, int, int]:
    """Compute clamped integer bounding box for a monitor with fractional edge cropping."""
    left_pct, top_pct, right_pct, bottom_pct = crop_pct
    l, t, r, b = rect
    w = r - l
    h = b - t

    bbox = (
        int(round(l + w * max(0.0, min(0.45, left_pct)))),
        int(round(t + h * max(0.0, min(0.45, top_pct)))),
        int(round(r - w * max(0.0, min(0.45, right_pct)))),
        int(round(b - h * max(0.0, min(0.45, bottom_pct)))),
    )
    if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
        return rect
    return bbox


def capture_monitor(
    mon: MonitorInfo,
    crop_pct: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
    grab_fn: Optional[Callable[..., Image.Image]] = None,
) -> Image.Image:
    """Silently capture a monitor region using Windows GDI without UI or cursor disruption."""
    bbox = compute_crop_bbox(mon.rect, crop_pct)
    grabber = ImageGrab.grab if grab_fn is None else grab_fn
    img = grabber(bbox=bbox, all_screens=True)
    if img.mode != "RGB":
        img = img.convert("RGB")
    return img


def save_capture(
    img: Image.Image,
    save_dir: Path,
    max_width: int = 1920,
    max_keep: int = 30,
    jpeg_quality: int = 92,
) -> Path:
    """Save a screenshot as a JPEG (downscaling only if wider than max_width) and prune old files."""
    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)

    out_img = img
    if out_img.mode != "RGB":
        out_img = out_img.convert("RGB")
    if max_width > 0 and out_img.width > max_width:
        scale = max_width / out_img.width
        new_size = (max_width, max(1, int(round(out_img.height * scale))))
        out_img = out_img.resize(new_size, Image.Resampling.LANCZOS)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    out_path = save_dir / f"capture_{stamp}.jpg"
    suffix_idx = 1
    while out_path.exists():
        out_path = save_dir / f"capture_{stamp}_{suffix_idx}.jpg"
        suffix_idx += 1

    out_img.save(out_path, format="JPEG", quality=jpeg_quality, optimize=True)

    # Prune oldest capture images beyond max_keep.
    if max_keep > 0:
        files = sorted(
            (
                p
                for p in save_dir.iterdir()
                if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}
            ),
            key=lambda p: (p.stat().st_mtime_ns, p.name),
        )
        for old in files[:-max_keep]:
            try:
                old.unlink()
            except OSError:
                pass

    return out_path


def compute_window_geometry(
    work_rect: tuple[int, int, int, int],
    width_ratio: float = 0.92,
    height_ratio: float = 0.92,
) -> tuple[int, int, int, int]:
    """Compute centered (x, y, width, height) inside a monitor work area (supports negative coords)."""
    wl, wt, wr, wb = work_rect
    ww = max(400, wr - wl)
    wh = max(300, wb - wt)

    target_w = max(720, min(ww, int(round(ww * width_ratio))))
    target_h = max(520, min(wh, int(round(wh * height_ratio))))
    target_x = wl + (ww - target_w) // 2
    target_y = wt + (wh - target_h) // 2
    return (target_x, target_y, target_w, target_h)


def move_tk_window_to_monitor(
    root,
    mon: MonitorInfo,
    width_ratio: float = 0.92,
    height_ratio: float = 0.92,
    activate: bool = False,
) -> tuple[int, int, int, int]:
    """Place a Tkinter top-level window centered inside mon.work_rect using Win32 SetWindowPos.

    Using SetWindowPos avoids Tkinter geometry string bugs with negative multi-monitor coordinates.
    """
    if win32gui is None or win32con is None:
        raise RuntimeError("窗口跨屏定位需要 Windows 环境的 pywin32 依赖。")

    target_x, target_y, target_w, target_h = compute_window_geometry(
        mon.work_rect, width_ratio=width_ratio, height_ratio=height_ratio
    )

    root.update_idletasks()
    hwnd = win32gui.GetParent(root.winfo_id()) or root.winfo_id()
    flags = win32con.SWP_NOZORDER
    if not activate:
        flags |= win32con.SWP_NOACTIVATE
    win32gui.SetWindowPos(hwnd, 0, target_x, target_y, target_w, target_h, flags)
    return (target_x, target_y, target_w, target_h)
