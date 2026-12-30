"""Dual-monitor automatic screen Q&A assistant powered by Antigravity CLI (agy.exe)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import scrolledtext, ttk
from typing import Callable, Optional, Sequence

from PIL import Image, ImageTk

from .agy_worker import AVAILABLE_MODELS, AgyWorker
from .config import AppConfig, parse_args
from .detector import ChangeDetector
from .formatting import HistoryEntry, classify_answer_lines
from .monitors import (
    MonitorInfo,
    capture_monitor,
    enable_dpi_awareness,
    get_default_pair,
    list_monitors,
    move_tk_window_to_monitor,
    save_capture,
)


# Dark slate palette
BG = "#0f172a"
SURFACE = "#1e293b"
SURFACE_ALT = "#263449"
BORDER = "#334155"
TEXT = "#e2e8f0"
TEXT_MUTED = "#94a3b8"
ACCENT = "#38bdf8"
GREEN = "#22c55e"
AMBER = "#f59e0b"
RED = "#ef4444"
BANNER_BG = "#3f2e12"
BANNER_FG = "#fde68a"

FONT_UI = ("Microsoft YaHei UI", 10)
FONT_UI_BOLD = ("Microsoft YaHei UI", 10, "bold")
FONT_UI_SM = ("Microsoft YaHei UI", 9)
FONT_MONO = "Consolas"


class DualScreenSolverApp:
    """GUI displayed exclusively on Monitor 2 while silently watching Monitor 1."""

    def __init__(
        self,
        config: Optional[AppConfig] = None,
        auto_start_worker: Optional[bool] = None,
        auto_start_watch: Optional[bool] = None,
    ) -> None:
        cfg = config if config is not None else AppConfig.default()
        if auto_start_worker is None:
            auto_start_worker = cfg.auto_start_worker
        if auto_start_watch is None:
            auto_start_watch = cfg.auto_start_watch

        self.config = cfg
        enable_dpi_awareness()

        self.root = tk.Tk()
        # Withdraw immediately so no frame ever flashes on Monitor 1.
        self.root.withdraw()
        self.root.title("双屏自动解题助手 · Antigravity")
        self.root.configure(bg=BG)
        self.root.minsize(780, 520)

        self._captures_dir = cfg.captures_dir
        self._captures_dir.mkdir(parents=True, exist_ok=True)

        self._monitors: list[MonitorInfo] = list_monitors()
        self._capture_mon, self._display_mon, self._has_secondary = get_default_pair(
            self._monitors
        )

        self._closed = False
        self._auto_watch = bool(auto_start_watch)
        self._watch_interval_s = cfg.watch_interval_s
        self._font_size = 13
        self._state_lock = threading.Lock()
        self._capture_mon_ref = self._capture_mon
        self._pending_manual_solve = threading.Event()
        self._reset_detector_flag = threading.Event()
        self._watch_stop = threading.Event()
        self._ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()

        self._detector = ChangeDetector(
            diff_threshold=cfg.diff_threshold,
            stable_threshold=cfg.stable_threshold,
            stable_seconds=cfg.stable_seconds,
            ignore_taskbar=cfg.ignore_taskbar,
            solve_on_start=cfg.solve_on_start,
        )

        self._history: list[HistoryEntry] = []
        self._active_entry_idx: Optional[int] = None
        self._selected_history_idx: Optional[int] = None
        self._streaming_active = False
        self._thumb_photo: Optional[ImageTk.PhotoImage] = None

        models = list(AVAILABLE_MODELS)
        if cfg.model not in {model_id for model_id, _ in models}:
            models.insert(0, (cfg.model, f"自定义 ({cfg.model})"))
        self._model_choices = models
        self._model_label_to_id = {label: model_id for model_id, label in models}
        self._model_id_to_label = {model_id: label for model_id, label in models}
        self._current_model_id = cfg.model
        self._known_monitor_devices = {m.device for m in self._monitors}

        self._setup_styles()
        self._build_ui()
        self._sync_monitor_selectors()
        self._update_banner_visibility()

        # Place on target monitor before showing the window.
        move_tk_window_to_monitor(
            self.root,
            self._display_mon,
            width_ratio=0.92,
            height_ratio=0.92,
            activate=True,
        )
        self.root.deiconify()

        self.worker = AgyWorker(
            work_dir=cfg.work_dir,
            model=self._current_model_id,
            max_turns=cfg.max_turns,
            agy_path=cfg.agy_path,
            on_ready=self._cb_worker_ready,
            on_status=self._cb_worker_status,
            on_turn_start=self._cb_worker_turn_start,
            on_delta=self._cb_worker_delta,
            on_done=self._cb_worker_done,
            on_error=self._cb_worker_error,
        )

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(40, self._drain_ui_queue)
        self.root.after(5000, self._check_hotplug)

        if auto_start_worker:
            self._set_status("正在预热反重力...", AMBER)
            self.worker.start()
        else:
            self._set_status("待机（未启动后台引擎）", TEXT_MUTED)

        if auto_start_watch:
            self._set_status(
                f"正在监听 {self._capture_mon.label}...", GREEN if auto_start_worker else AMBER
            )

        self._watch_thread = threading.Thread(
            target=self._watch_loop,
            name="ScreenWatchLoop",
            daemon=True,
        )
        self._watch_thread.start()

    # ------------------------------------------------------------------
    # UI Construction & Styling
    # ------------------------------------------------------------------

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "Dark.TCombobox",
            fieldbackground=SURFACE_ALT,
            background=SURFACE_ALT,
            foreground=TEXT,
            arrowcolor=TEXT,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=4,
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", SURFACE_ALT)],
            foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", SURFACE_ALT)],
            selectforeground=[("readonly", TEXT)],
        )
        self.root.option_add("*TCombobox*Listbox.background", SURFACE)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#0284c7")
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

    def _make_button(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        bg: str = SURFACE_ALT,
        fg: str = TEXT,
        active_bg: str = BORDER,
        padx: int = 10,
        pady: int = 5,
    ) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=active_bg,
            activeforeground=fg,
            relief=tk.FLAT,
            bd=0,
            padx=padx,
            pady=pady,
            cursor="hand2",
            font=FONT_UI_SM,
            highlightthickness=1,
            highlightbackground=BORDER,
        )

    def _build_ui(self) -> None:
        # Single-monitor hint banner (shown only when no secondary monitor is attached)
        self._banner_frame = tk.Frame(self.root, bg=BANNER_BG, padx=12, pady=7)
        self._banner_label = tk.Label(
            self._banner_frame,
            text="当前仅检测到 1 块屏幕：接上副屏后会自动移至副屏，也可点击「刷新屏幕并移至副屏」。",
            bg=BANNER_BG,
            fg=BANNER_FG,
            font=FONT_UI_SM,
            anchor="w",
        )
        self._banner_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._banner_btn = self._make_button(
            self._banner_frame,
            "刷新屏幕并移至副屏",
            self.refresh_monitors_and_move,
            bg="#92400e",
            fg="#fef3c7",
            active_bg="#b45309",
        )
        self._banner_btn.pack(side=tk.RIGHT, padx=(8, 0))

        # Top Toolbar
        toolbar = tk.Frame(
            self.root, bg=SURFACE, padx=12, pady=8, highlightthickness=1, highlightbackground=BORDER
        )
        toolbar.pack(fill=tk.X)

        status_wrap = tk.Frame(toolbar, bg=SURFACE)
        status_wrap.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self._status_dot = tk.Canvas(
            status_wrap, width=12, height=12, bg=SURFACE, highlightthickness=0
        )
        self._status_dot.pack(side=tk.LEFT, padx=(0, 6), pady=2)
        self._status_dot_item = self._status_dot.create_oval(2, 2, 10, 10, fill=AMBER, outline="")

        self._status_var = tk.StringVar(value="初始化中...")
        self._status_label = tk.Label(
            status_wrap,
            textvariable=self._status_var,
            bg=SURFACE,
            fg=TEXT,
            font=FONT_UI_BOLD,
            anchor="w",
        )
        self._status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        controls_right = tk.Frame(toolbar, bg=SURFACE)
        controls_right.pack(side=tk.RIGHT)

        self._watch_btn = self._make_button(
            controls_right,
            "自动监听: 开" if self._auto_watch else "自动监听: 关",
            self.toggle_auto_watch,
            bg="#15803d" if self._auto_watch else SURFACE_ALT,
            fg="#ffffff" if self._auto_watch else TEXT,
            active_bg="#16a34a" if self._auto_watch else BORDER,
        )
        self._watch_btn.pack(side=tk.LEFT, padx=(0, 6))

        self._capture_btn = self._make_button(
            controls_right,
            "立即截屏解题",
            self.trigger_manual_capture,
            bg="#0284c7",
            fg="#ffffff",
            active_bg="#0369a1",
        )
        self._capture_btn.pack(side=tk.LEFT, padx=(0, 8))

        tk.Label(controls_right, text="模型:", bg=SURFACE, fg=TEXT_MUTED, font=FONT_UI_SM).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        self._model_var = tk.StringVar(value=self._model_id_to_label[self._current_model_id])
        self._model_combo = ttk.Combobox(
            controls_right,
            textvariable=self._model_var,
            values=[label for _, label in self._model_choices],
            state="readonly",
            width=22,
            style="Dark.TCombobox",
            font=FONT_UI_SM,
        )
        self._model_combo.pack(side=tk.LEFT, padx=(0, 8))
        self._model_combo.bind("<<ComboboxSelected>>", self._on_model_changed)

        self._refresh_btn = self._make_button(
            controls_right, "刷新屏幕", self.refresh_monitors_and_move
        )
        self._refresh_btn.pack(side=tk.LEFT, padx=(0, 6))

        self._reset_btn = self._make_button(controls_right, "重置会话", self.reset_session)
        self._reset_btn.pack(side=tk.LEFT)

        # Compact Settings Bar
        settings = tk.Frame(self.root, bg="#141e31", padx=12, pady=6)
        settings.pack(fill=tk.X)

        tk.Label(settings, text="截屏目标:", bg="#141e31", fg=TEXT_MUTED, font=FONT_UI_SM).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        self._capture_mon_var = tk.StringVar()
        self._capture_mon_combo = ttk.Combobox(
            settings,
            textvariable=self._capture_mon_var,
            state="readonly",
            width=22,
            style="Dark.TCombobox",
            font=FONT_UI_SM,
        )
        self._capture_mon_combo.pack(side=tk.LEFT, padx=(0, 10))
        self._capture_mon_combo.bind("<<ComboboxSelected>>", self._on_capture_mon_changed)

        tk.Label(settings, text="显示窗口:", bg="#141e31", fg=TEXT_MUTED, font=FONT_UI_SM).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        self._display_mon_var = tk.StringVar()
        self._display_mon_combo = ttk.Combobox(
            settings,
            textvariable=self._display_mon_var,
            state="readonly",
            width=22,
            style="Dark.TCombobox",
            font=FONT_UI_SM,
        )
        self._display_mon_combo.pack(side=tk.LEFT, padx=(0, 12))
        self._display_mon_combo.bind("<<ComboboxSelected>>", self._on_display_mon_changed)

        # Sliders
        self._diff_var = tk.DoubleVar(value=self._detector.diff_threshold)
        self._diff_lbl_var = tk.StringVar(value=f"变化阈值: {self._diff_var.get():.1f}%")
        tk.Label(
            settings, textvariable=self._diff_lbl_var, bg="#141e31", fg=TEXT_MUTED, font=FONT_UI_SM
        ).pack(side=tk.LEFT, padx=(0, 4))
        diff_scale = tk.Scale(
            settings,
            from_=1.5,
            to=12.0,
            resolution=0.5,
            orient=tk.HORIZONTAL,
            variable=self._diff_var,
            command=self._on_diff_changed,
            showvalue=False,
            length=85,
            bg="#141e31",
            fg=TEXT,
            troughcolor=SURFACE_ALT,
            highlightthickness=0,
            bd=0,
            sliderrelief=tk.FLAT,
            activebackground=ACCENT,
        )
        diff_scale.pack(side=tk.LEFT, padx=(0, 12))

        self._stable_var = tk.DoubleVar(value=self._detector.stable_seconds)
        self._stable_lbl_var = tk.StringVar(value=f"稳定等待: {self._stable_var.get():.1f}s")
        tk.Label(
            settings,
            textvariable=self._stable_lbl_var,
            bg="#141e31",
            fg=TEXT_MUTED,
            font=FONT_UI_SM,
        ).pack(side=tk.LEFT, padx=(0, 4))
        stable_scale = tk.Scale(
            settings,
            from_=0.8,
            to=4.0,
            resolution=0.2,
            orient=tk.HORIZONTAL,
            variable=self._stable_var,
            command=self._on_stable_changed,
            showvalue=False,
            length=85,
            bg="#141e31",
            fg=TEXT,
            troughcolor=SURFACE_ALT,
            highlightthickness=0,
            bd=0,
            sliderrelief=tk.FLAT,
            activebackground=ACCENT,
        )
        stable_scale.pack(side=tk.LEFT, padx=(0, 12))

        self._ignore_taskbar_var = tk.BooleanVar(value=self._detector.ignore_taskbar)
        tk.Checkbutton(
            settings,
            text="忽略任务栏",
            variable=self._ignore_taskbar_var,
            command=self._on_ignore_taskbar_changed,
            bg="#141e31",
            fg=TEXT,
            selectcolor=SURFACE_ALT,
            activebackground="#141e31",
            activeforeground=TEXT,
            font=FONT_UI_SM,
            highlightthickness=0,
        ).pack(side=tk.LEFT, padx=(0, 10))

        self._topmost_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            settings,
            text="窗口置顶",
            variable=self._topmost_var,
            command=self._on_topmost_changed,
            bg="#141e31",
            fg=TEXT,
            selectcolor=SURFACE_ALT,
            activebackground="#141e31",
            activeforeground=TEXT,
            font=FONT_UI_SM,
            highlightthickness=0,
        ).pack(side=tk.LEFT)

        # Main Split Content
        body = tk.Frame(self.root, bg=BG, padx=10, pady=10)
        body.pack(fill=tk.BOTH, expand=True)

        # Left Panel: Preview Thumbnail + History List
        left_panel = tk.Frame(
            body, width=265, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER
        )
        left_panel.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))
        left_panel.pack_propagate(False)

        tk.Label(
            left_panel,
            text="最新截图预览",
            bg=SURFACE,
            fg=TEXT_MUTED,
            font=FONT_UI_SM,
            anchor="w",
        ).pack(fill=tk.X, padx=10, pady=(10, 4))

        thumb_box = tk.Frame(left_panel, width=240, height=136, bg="#0b1220")
        thumb_box.pack(padx=10, pady=(0, 4))
        thumb_box.pack_propagate(False)
        self._thumb_label = tk.Label(
            thumb_box,
            text="等待主屏截屏...",
            bg="#0b1220",
            fg=TEXT_MUTED,
            font=FONT_UI_SM,
        )
        self._thumb_label.pack(fill=tk.BOTH, expand=True)

        self._thumb_meta_var = tk.StringVar(value="无鼠标/键盘占用 · 主屏零弹窗")
        tk.Label(
            left_panel,
            textvariable=self._thumb_meta_var,
            bg=SURFACE,
            fg=TEXT_MUTED,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
        ).pack(fill=tk.X, padx=10, pady=(0, 8))

        sep = tk.Frame(left_panel, height=1, bg=BORDER)
        sep.pack(fill=tk.X, padx=10, pady=4)

        tk.Label(
            left_panel,
            text="解题历史",
            bg=SURFACE,
            fg=TEXT_MUTED,
            font=FONT_UI_SM,
            anchor="w",
        ).pack(fill=tk.X, padx=10, pady=(6, 4))

        hist_wrap = tk.Frame(left_panel, bg=SURFACE)
        hist_wrap.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        hist_scroll = tk.Scrollbar(hist_wrap, bg=SURFACE_ALT)
        hist_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self._history_list = tk.Listbox(
            hist_wrap,
            bg="#0b1220",
            fg=TEXT,
            selectbackground="#0284c7",
            selectforeground="#ffffff",
            activestyle="none",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            font=("Microsoft YaHei UI", 9),
            yscrollcommand=hist_scroll.set,
        )
        self._history_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        hist_scroll.config(command=self._history_list.yview)
        self._history_list.bind("<<ListboxSelect>>", self._on_history_select)

        # Right Panel: Answer Viewer
        right_panel = tk.Frame(
            body, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER
        )
        right_panel.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        ans_header = tk.Frame(right_panel, bg=SURFACE, padx=14, pady=9)
        ans_header.pack(fill=tk.X)

        tk.Label(
            ans_header,
            text="解答结果",
            bg=SURFACE,
            fg=TEXT,
            font=("Microsoft YaHei UI", 12, "bold"),
        ).pack(side=tk.LEFT)

        self._elapsed_var = tk.StringVar(value="")
        tk.Label(
            ans_header,
            textvariable=self._elapsed_var,
            bg=SURFACE,
            fg=TEXT_MUTED,
            font=FONT_UI_SM,
        ).pack(side=tk.LEFT, padx=(12, 0))

        hdr_btns = tk.Frame(ans_header, bg=SURFACE)
        hdr_btns.pack(side=tk.RIGHT)

        self._make_button(hdr_btns, "A-", lambda: self._adjust_font(-1), padx=8, pady=3).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        self._make_button(hdr_btns, "A+", lambda: self._adjust_font(1), padx=8, pady=3).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        self._copy_btn = self._make_button(
            hdr_btns, "复制答案", self.copy_current_answer, padx=10, pady=3
        )
        self._copy_btn.pack(side=tk.LEFT)

        tk.Frame(right_panel, height=1, bg=BORDER).pack(fill=tk.X)

        text_wrap = tk.Frame(right_panel, bg="#0b1220", padx=2, pady=2)
        text_wrap.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        self._answer_text = scrolledtext.ScrolledText(
            text_wrap,
            wrap=tk.WORD,
            bg="#0b1220",
            fg=TEXT,
            insertbackground=TEXT,
            selectbackground="#0284c7",
            relief=tk.FLAT,
            bd=0,
            padx=14,
            pady=12,
            spacing1=3,
            spacing2=2,
            spacing3=4,
            font=("Microsoft YaHei UI", self._font_size),
            state=tk.DISABLED,
        )
        self._answer_text.pack(fill=tk.BOTH, expand=True)
        self._configure_text_tags()
        self._render_answer_text(
            "【状态】已就绪，正在后台预热反重力。\n\n"
            "• 在主屏打开题目后，本软件会在后台静默截图并自动发送到反重力。\n"
            "• 主屏不会出现任何弹窗、闪屏或遮罩，也不会占用鼠标与键盘。\n"
            "• 答案将自动流式显示在当前窗口。"
        )

    def _configure_text_tags(self) -> None:
        fs = self._font_size
        self._answer_text.tag_configure(
            "heading_answer",
            foreground="#34d399",
            font=("Microsoft YaHei UI", fs + 2, "bold"),
            spacing1=6,
            spacing3=4,
        )
        self._answer_text.tag_configure(
            "answer_body",
            foreground="#f8fafc",
            font=("Microsoft YaHei UI", fs + 1, "bold"),
        )
        self._answer_text.tag_configure(
            "heading_section",
            foreground=ACCENT,
            font=("Microsoft YaHei UI", fs + 1, "bold"),
            spacing1=10,
            spacing3=3,
        )
        self._answer_text.tag_configure(
            "status_line",
            foreground=AMBER,
            font=("Microsoft YaHei UI", fs, "bold"),
        )
        self._answer_text.tag_configure(
            "code_block",
            foreground="#cbd5e1",
            background="#172033",
            font=(FONT_MONO, max(10, fs - 1)),
            lmargin1=14,
            lmargin2=14,
            rmargin=10,
        )

    def _render_answer_text(self, content: str) -> None:
        widget = self._answer_text
        widget.config(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        for raw_line, tag in classify_answer_lines(content):
            if tag is None:
                widget.insert(tk.END, raw_line)
            else:
                widget.insert(tk.END, raw_line, tag)
        widget.config(state=tk.DISABLED)

    def _append_answer_delta(self, delta: str) -> None:
        # Re-render when heading markers arrive so tags always stay accurate.
        if self._active_entry_idx is None or self._selected_history_idx != self._active_entry_idx:
            return
        entry = self._history[self._active_entry_idx]
        if any(marker in delta for marker in ("【", "```", "\n")):
            self._render_answer_text(entry.answer)
        else:
            widget = self._answer_text
            widget.config(state=tk.NORMAL)
            widget.insert(tk.END, delta)
            widget.config(state=tk.DISABLED)
        self._answer_text.see(tk.END)

    def _adjust_font(self, delta: int) -> None:
        self._font_size = max(10, min(24, self._font_size + delta))
        self._answer_text.configure(font=("Microsoft YaHei UI", self._font_size))
        self._configure_text_tags()
        if (
            self._selected_history_idx is not None
            and 0 <= self._selected_history_idx < len(self._history)
        ):
            self._render_answer_text(self._history[self._selected_history_idx].answer)

    # ------------------------------------------------------------------
    # Monitor Management
    # ------------------------------------------------------------------

    def _sync_monitor_selectors(self) -> None:
        labels = [m.label for m in self._monitors]
        self._capture_mon_combo["values"] = labels
        self._display_mon_combo["values"] = labels
        self._capture_mon_var.set(self._capture_mon.label)
        self._display_mon_var.set(self._display_mon.label)

    def _update_banner_visibility(self) -> None:
        if self._has_secondary:
            self._banner_frame.pack_forget()
        else:
            # Ensure banner stays at the very top above toolbar.
            children = self.root.pack_slaves()
            if children and children[0] is not self._banner_frame:
                self._banner_frame.pack(side=tk.TOP, fill=tk.X, before=children[0])
            elif not children:
                self._banner_frame.pack(side=tk.TOP, fill=tk.X)

    def refresh_monitors_and_move(self, activate: bool = True) -> None:
        self._monitors = list_monitors()
        self._capture_mon, self._display_mon, self._has_secondary = get_default_pair(
            self._monitors
        )
        self._known_monitor_devices = {m.device for m in self._monitors}
        with self._state_lock:
            self._capture_mon_ref = self._capture_mon
        self._sync_monitor_selectors()
        self._update_banner_visibility()
        move_tk_window_to_monitor(
            self.root,
            self._display_mon,
            width_ratio=0.92,
            height_ratio=0.92,
            activate=activate,
        )
        if self._has_secondary:
            self._set_status(
                f"已移至 {self._display_mon.label} · 截屏目标 {self._capture_mon.label}",
                GREEN if self._auto_watch else TEXT_MUTED,
            )
        else:
            self._set_status("仅检测到 1 块屏幕，已保持当前窗口位置", AMBER)

    def _check_hotplug(self) -> None:
        if self._closed:
            return
        try:
            current = list_monitors()
            current_devices = {m.device for m in current}
            if (not self._has_secondary and len(current) >= 2) or (
                current_devices != self._known_monitor_devices
            ):
                self._monitors = current
                self._known_monitor_devices = current_devices
                self._capture_mon, self._display_mon, self._has_secondary = get_default_pair(
                    current
                )
                with self._state_lock:
                    self._capture_mon_ref = self._capture_mon
                self._sync_monitor_selectors()
                self._update_banner_visibility()
                if self._has_secondary:
                    move_tk_window_to_monitor(
                        self.root,
                        self._display_mon,
                        width_ratio=0.92,
                        height_ratio=0.92,
                        activate=False,
                    )
                    self._set_status(
                        f"检测到副屏，已自动移至 {self._display_mon.label}",
                        GREEN if self._auto_watch else TEXT_MUTED,
                    )
        except Exception:
            pass
        if not self._closed:
            self.root.after(5000, self._check_hotplug)

    def _on_capture_mon_changed(self, _event=None) -> None:
        label = self._capture_mon_var.get()
        chosen = next((m for m in self._monitors if m.label == label), None)
        if chosen is not None:
            self._capture_mon = chosen
            with self._state_lock:
                self._capture_mon_ref = chosen
            self._reset_detector_flag.set()
            self._set_status(
                f"截屏目标已切换为 {chosen.label}", GREEN if self._auto_watch else TEXT_MUTED
            )

    def _on_display_mon_changed(self, _event=None) -> None:
        label = self._display_mon_var.get()
        chosen = next((m for m in self._monitors if m.label == label), None)
        if chosen is not None:
            self._display_mon = chosen
            move_tk_window_to_monitor(
                self.root, chosen, width_ratio=0.92, height_ratio=0.92, activate=False
            )

    # ------------------------------------------------------------------
    # Controls Callbacks
    # ------------------------------------------------------------------

    def toggle_auto_watch(self) -> None:
        self._auto_watch = not self._auto_watch
        if self._auto_watch:
            self._watch_btn.config(
                text="自动监听: 开", bg="#15803d", fg="#ffffff", activebackground="#16a34a"
            )
            self._reset_detector_flag.set()
            self._set_status(f"已开启自动监听 · {self._capture_mon.label}", GREEN)
        else:
            self._watch_btn.config(
                text="自动监听: 关", bg=SURFACE_ALT, fg=TEXT, activebackground=BORDER
            )
            self._set_status("自动监听已暂停（仍可点击立即截屏解题）", TEXT_MUTED)

    def trigger_manual_capture(self) -> None:
        self._pending_manual_solve.set()
        self._set_status(f"正在静默截取 {self._capture_mon.label}...", ACCENT)

    def _on_model_changed(self, _event=None) -> None:
        label = self._model_var.get()
        model_id = self._model_label_to_id.get(label)
        if not model_id or model_id == self._current_model_id:
            return
        self._current_model_id = model_id
        self._set_status(f"正在切换模型至 {label}...", AMBER)
        self.worker.restart(model=model_id)

    def reset_session(self) -> None:
        self._set_status("正在重置反重力会话...", AMBER)
        self.worker.restart(model=self._current_model_id)

    def _on_diff_changed(self, _value: str) -> None:
        val = float(self._diff_var.get())
        self._detector.diff_threshold = val
        self._diff_lbl_var.set(f"变化阈值: {val:.1f}%")

    def _on_stable_changed(self, _value: str) -> None:
        val = float(self._stable_var.get())
        self._detector.stable_seconds = val
        self._stable_lbl_var.set(f"稳定等待: {val:.1f}s")

    def _on_ignore_taskbar_changed(self) -> None:
        self._detector.set_ignore_taskbar(bool(self._ignore_taskbar_var.get()))

    def _on_topmost_changed(self) -> None:
        self.root.attributes("-topmost", bool(self._topmost_var.get()))

    def copy_current_answer(self) -> None:
        if (
            self._selected_history_idx is not None
            and 0 <= self._selected_history_idx < len(self._history)
        ):
            content = self._history[self._selected_history_idx].answer
        else:
            content = self._answer_text.get("1.0", tk.END).strip()
        if not content:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        old_text = self._copy_btn.cget("text")
        self._copy_btn.config(text="已复制 ✓")
        self.root.after(
            1200, lambda: self._copy_btn.config(text=old_text) if not self._closed else None
        )

    def _on_history_select(self, _event=None) -> None:
        selection = self._history_list.curselection()
        if not selection:
            return
        idx = int(selection[0])
        if 0 <= idx < len(self._history):
            self._selected_history_idx = idx
            entry = self._history[idx]
            self._render_answer_text(entry.answer or "正在解题中，请稍候...")
            self._elapsed_var.set(
                f"耗时 {entry.duration_s:.1f}s" if entry.duration_s is not None else entry.status
            )
            self._show_thumbnail(entry.image_path)

    # ------------------------------------------------------------------
    # Background Screen Watch Loop
    # ------------------------------------------------------------------

    def _watch_loop(self) -> None:
        last_ui_state = ""
        while not self._watch_stop.is_set():
            manual = self._pending_manual_solve.is_set()
            if self._reset_detector_flag.is_set():
                self._reset_detector_flag.clear()
                self._detector.reset(solve_on_start=self.config.solve_on_start)
                last_ui_state = ""

            if not manual and not self._auto_watch:
                self._watch_stop.wait(0.25)
                continue

            with self._state_lock:
                mon = self._capture_mon_ref

            try:
                img = capture_monitor(mon)
            except Exception as exc:
                self._post_ui(lambda e=exc: self._set_status(f"截屏失败：{e}", RED))
                self._watch_stop.wait(1.0)
                continue

            if manual:
                self._pending_manual_solve.clear()
                self._detector.mark_solved(img)
                last_ui_state = "TRIGGER"
                try:
                    path = save_capture(
                        img,
                        self._captures_dir,
                        max_width=self.config.max_capture_width,
                        max_keep=self.config.max_keep_captures,
                        jpeg_quality=self.config.jpeg_quality,
                    )
                    self._post_ui(lambda p=path: self._on_capture_submitted(p))
                    self.worker.submit_image(path)
                except Exception as exc:
                    self._post_ui(lambda e=exc: self._set_status(f"保存截图失败：{e}", RED))
                self._watch_stop.wait(self._watch_interval_s)
                continue

            state, diff_score = self._detector.feed(img)
            if state == "TRIGGER":
                last_ui_state = "TRIGGER"
                try:
                    path = save_capture(
                        img,
                        self._captures_dir,
                        max_width=self.config.max_capture_width,
                        max_keep=self.config.max_keep_captures,
                        jpeg_quality=self.config.jpeg_quality,
                    )
                    self._post_ui(lambda p=path: self._on_capture_submitted(p))
                    self.worker.submit_image(path)
                except Exception as exc:
                    self._post_ui(lambda e=exc: self._set_status(f"保存截图失败：{e}", RED))
            elif state == "CHANGING" and not self.worker.is_busy:
                if last_ui_state != "CHANGING":
                    last_ui_state = "CHANGING"
                    self._post_ui(
                        lambda d=diff_score: self._set_status(
                            f"检测到画面变化 ({d:.1f}%)，等待稳定...", AMBER
                        )
                    )
            elif state == "STABILIZING" and not self.worker.is_busy:
                if last_ui_state != "STABILIZING":
                    last_ui_state = "STABILIZING"
                    self._post_ui(
                        lambda: self._set_status("画面已静止，即将自动截屏解题...", ACCENT)
                    )
            elif state == "IDLE" and not self.worker.is_busy:
                if last_ui_state != "IDLE" and self.worker.ready_event.is_set():
                    last_ui_state = "IDLE"
                    self._post_ui(
                        lambda m=mon: self._set_status(f"监听中 · {m.label}", GREEN)
                    )

            self._watch_stop.wait(self._watch_interval_s)

    def _on_capture_submitted(self, image_path: Path) -> None:
        self._show_thumbnail(image_path)
        self._thumb_meta_var.set(f"{image_path.name}")

    def _show_thumbnail(self, image_path: Path) -> None:
        try:
            with Image.open(image_path) as im:
                im.thumbnail((236, 132), Image.Resampling.LANCZOS)
                photo = ImageTk.PhotoImage(im)
        except Exception:
            return
        self._thumb_photo = photo
        self._thumb_label.config(image=photo, text="")

    # ------------------------------------------------------------------
    # Worker Callbacks (marshaled onto UI thread without stealing focus)
    # ------------------------------------------------------------------

    def _post_ui(self, fn: Callable[[], None]) -> None:
        if not self._closed:
            self._ui_queue.put(fn)

    def _drain_ui_queue(self) -> None:
        if self._closed:
            return
        try:
            while True:
                fn = self._ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        if not self._closed:
            self.root.after(40, self._drain_ui_queue)

    def _set_status(self, message: str, color: str = TEXT_MUTED) -> None:
        self._status_var.set(message)
        self._status_dot.itemconfig(self._status_dot_item, fill=color)

    def _cb_worker_ready(self, conv_id: str) -> None:
        short_id = conv_id[:8] if conv_id else ""

        def _apply() -> None:
            if not self.worker.is_busy:
                if self._auto_watch:
                    self._set_status(
                        f"已就绪({short_id}) · 监听 {self._capture_mon.label}", GREEN
                    )
                else:
                    self._set_status(f"反重力已就绪({short_id}) · 自动监听已暂停", TEXT_MUTED)

        self._post_ui(_apply)

    def _cb_worker_status(self, message: str) -> None:
        self._post_ui(lambda: self._set_status(message, ACCENT))

    def _cb_worker_turn_start(self, image_path: Path) -> None:
        def _apply() -> None:
            ts = datetime.now().strftime("%H:%M:%S")
            entry = HistoryEntry(timestamp=ts, image_path=image_path, answer="", status="解题中")
            self._history.insert(0, entry)
            # Keep history list bounded cleanly.
            if len(self._history) > 40:
                self._history.pop()
                self._history_list.delete(tk.END)
            self._history_list.insert(0, entry.preview_title())
            self._active_entry_idx = 0
            self._selected_history_idx = 0
            self._streaming_active = True
            self._history_list.selection_clear(0, tk.END)
            self._history_list.selection_set(0)
            self._elapsed_var.set("解题中...")
            self._show_thumbnail(image_path)
            self._render_answer_text("【状态】反重力正在读取截图并分析题目，请稍候…\n")
            self._set_status("反重力解题中...", ACCENT)

        self._post_ui(_apply)

    def _cb_worker_delta(self, delta: str) -> None:
        def _apply() -> None:
            if self._active_entry_idx is None or not self._history:
                return
            entry = self._history[self._active_entry_idx]
            if not entry.answer:
                # Clear placeholder line on first streamed token.
                entry.answer = delta
                if self._selected_history_idx == self._active_entry_idx:
                    self._render_answer_text(entry.answer)
            else:
                entry.answer += delta
                self._append_answer_delta(delta)

        self._post_ui(_apply)

    def _cb_worker_done(self, final_text: str, duration_s: float, status: str) -> None:
        def _apply() -> None:
            self._streaming_active = False
            if (
                self._active_entry_idx is not None
                and 0 <= self._active_entry_idx < len(self._history)
            ):
                entry = self._history[self._active_entry_idx]
                entry.answer = final_text.strip() or entry.answer or "【状态】未返回解答内容。"
                entry.duration_s = duration_s
                entry.status = "已完成" if status == "SUCCESS" else status
                self._history_list.delete(self._active_entry_idx)
                self._history_list.insert(self._active_entry_idx, entry.preview_title())
                if self._selected_history_idx == self._active_entry_idx:
                    self._history_list.selection_clear(0, tk.END)
                    self._history_list.selection_set(self._active_entry_idx)
                    self._render_answer_text(entry.answer)
                    self._elapsed_var.set(f"耗时 {duration_s:.1f}s")
            if self._auto_watch:
                self._set_status(
                    f"解答完成 ({duration_s:.1f}s) · 继续监听 {self._capture_mon.label}", GREEN
                )
            else:
                self._set_status(f"解答完成 ({duration_s:.1f}s)", GREEN)

        self._post_ui(_apply)

    def _cb_worker_error(self, message: str) -> None:
        self._post_ui(lambda: self._set_status(message, RED))

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def run(self) -> None:
        self.root.mainloop()

    def on_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._watch_stop.set()
        try:
            self.worker.stop()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


def main(argv: Optional[Sequence[str]] = None) -> None:
    cfg = parse_args(argv)
    app = DualScreenSolverApp(config=cfg)
    app.run()


if __name__ == "__main__":
    main()
