"""Persistent warm Antigravity CLI (agy.exe) worker communicating over stream-json."""

from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import threading
import time
from typing import Any, Callable, Optional


AVAILABLE_MODELS: list[tuple[str, str]] = [
    ("gemini-4-hydrogen-low", "Hydrogen 极速 (推荐日常)"),
    ("gemini-4-hydrogen-medium", "Hydrogen 均衡"),
    ("gemini-4-neon-medium", "Neon 强推理 (难题/数学/算法)"),
    ("gemini-4-neon-high", "Neon 深度推理"),
]

SOLVER_PROMPT_TEMPLATE = (
    "请立即调用 read_file 查看本地截图文件：{image_path}\n"
    "要求：\n"
    "1. 不要修改任何文件，不要执行命令行，不要联网搜索（除非题目确实需要查证冷门事实）；直接用中文作答。\n"
    "2. 如果截图中没有明确的题目/练习/选择题/填空题/计算题/编程题（例如只是桌面、空白页、普通聊天或文件管理器），请只简短回复：\n"
    "【状态】当前屏幕未检测到明确题目。\n"
    "3. 如果检测到题目，请按以下简洁结构输出（多道题请按题号依次列出）：\n"
    "【核心答案】\n"
    "（在最开头直接写出最终答案 / 选项字母 / 关键结论，方便一眼看清）\n"
    "【题干识别】\n"
    "（简要概括截图中的题目）\n"
    "【解析步骤】\n"
    "（清晰简练的推导步骤、公式说明；若是编程题给出干净可直接运行的代码与复杂度说明）"
)

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_agy_executable(explicit_path: Optional[Path] = None) -> Path:
    """Locate the installed Antigravity CLI executable.

    Resolution order:
      1. ``explicit_path`` argument (if provided)
      2. ``AGY_EXECUTABLE`` environment variable
      3. ``agy`` found via system ``PATH``
      4. ``%LOCALAPPDATA%/agy/bin/agy.exe`` on Windows
    """
    if explicit_path is not None:
        candidate = Path(explicit_path)
        if candidate.is_file():
            return candidate
        raise FileNotFoundError(f"指定的 Antigravity CLI 路径不存在：{candidate}")

    env_path = os.environ.get("AGY_EXECUTABLE", "").strip()
    if env_path:
        candidate = Path(env_path)
        if candidate.is_file():
            return candidate
        raise FileNotFoundError(f"环境变量 AGY_EXECUTABLE 指向的路径不存在：{candidate}")

    which_path = shutil.which("agy")
    if which_path:
        return Path(which_path)

    local_app = os.environ.get("LOCALAPPDATA", "")
    candidate = Path(local_app) / "agy" / "bin" / "agy.exe"
    if local_app and candidate.is_file():
        return candidate

    raise FileNotFoundError(
        "未找到 Antigravity CLI (agy.exe)。请确认已加入系统 PATH、"
        "设置 AGY_EXECUTABLE 环境变量，或安装于 %LOCALAPPDATA%\\agy\\bin\\agy.exe。"
    )


def _kill_process_tree(pid: int) -> None:
    """Force-terminate a subprocess tree without showing any console window."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=_CREATE_NO_WINDOW,
                check=False,
            )
        except Exception:
            pass
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except Exception:
            pass


class AgyWorker:
    """Manages a persistent warm agy.exe process using NDJSON stream-json protocol."""

    def __init__(
        self,
        work_dir: Path,
        model: str = "gemini-4-hydrogen-low",
        max_turns: int = 10,
        agy_path: Optional[Path] = None,
        popen_factory: Optional[Callable[..., Any]] = None,
        on_ready: Optional[Callable[[str], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_turn_start: Optional[Callable[[Path], None]] = None,
        on_delta: Optional[Callable[[str], None]] = None,
        on_done: Optional[Callable[[str, float, str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.work_dir = Path(work_dir)
        self.model = model
        self.max_turns = max(1, int(max_turns))
        self.agy_path = Path(agy_path) if agy_path is not None else None
        self._popen_factory = subprocess.Popen if popen_factory is None else popen_factory

        self.on_ready = on_ready
        self.on_status = on_status
        self.on_turn_start = on_turn_start
        self.on_delta = on_delta
        self.on_done = on_done
        self.on_error = on_error

        self.ready_event = threading.Event()
        self.conversation_id: Optional[str] = None

        self._lock = threading.RLock()
        self._proc: Optional[Any] = None
        self._stdout_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._stderr_tail: deque[str] = deque(maxlen=40)
        self._stopped = False
        self._starting = False
        self._busy = False
        self._turn_count = 0
        self._generation = 0
        self._restart_after_turn = False
        self._pending_image: Optional[Path] = None
        self._current_image: Optional[Path] = None
        self._current_text_chunks: list[str] = []
        self._turn_started_at = 0.0

    @property
    def is_alive(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    @property
    def is_busy(self) -> bool:
        with self._lock:
            return self._busy

    @property
    def turn_count(self) -> int:
        with self._lock:
            return self._turn_count

    def start(self) -> None:
        """Start (or warm up) the persistent agy.exe process asynchronously."""
        with self._lock:
            self._stopped = False
            if self._starting or (self._proc is not None and self._proc.poll() is None):
                return
            self._starting = True
            self._generation += 1
            gen = self._generation
            model = self.model
            self.ready_event.clear()
            self.conversation_id = None
            self._turn_count = 0
            self._busy = False
            self._restart_after_turn = False
            self._stderr_tail.clear()

        self._emit_status("正在预热反重力...")
        thread = threading.Thread(
            target=self._spawn_worker,
            args=(gen, model),
            name="AgyWorkerLauncher",
            daemon=True,
        )
        thread.start()

    def _spawn_worker(self, gen: int, model: str) -> None:
        try:
            agy_path = find_agy_executable(self.agy_path)
            self.work_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                str(agy_path),
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--model",
                model,
                "--disable-slash-commands",
            ]
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            popen_kwargs: dict[str, Any] = {
                "cwd": str(self.work_dir),
                "stdin": subprocess.PIPE,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "bufsize": 1,
                "env": env,
            }
            if _CREATE_NO_WINDOW:
                popen_kwargs["creationflags"] = _CREATE_NO_WINDOW
            proc = self._popen_factory(cmd, **popen_kwargs)
        except Exception as exc:
            with self._lock:
                if gen != self._generation:
                    return
                self._starting = False
            self._emit_error(f"启动反重力 CLI 失败：{exc}")
            return

        with self._lock:
            if self._stopped or gen != self._generation:
                self._starting = False
                self._terminate_proc_locked(proc)
                return
            self._proc = proc
            self._starting = False
            self._stdout_thread = threading.Thread(
                target=self._read_stdout,
                args=(proc, gen),
                name=f"AgyStdout-{gen}",
                daemon=True,
            )
            self._stderr_thread = threading.Thread(
                target=self._read_stderr,
                args=(proc, gen),
                name=f"AgyStderr-{gen}",
                daemon=True,
            )
            self._stdout_thread.start()
            self._stderr_thread.start()

    def restart(self, model: Optional[str] = None) -> None:
        """Stop current agy.exe session and launch a fresh one (optionally switching model)."""
        pending: Optional[Path]
        with self._lock:
            if model is not None:
                self.model = model
            pending = self._pending_image
            self._stopped = False
            self._generation += 1
            old_proc = self._proc
            self._proc = None
            self._starting = False
            self._busy = False
            self._turn_count = 0
            self._restart_after_turn = False
            self._current_image = None
            self._current_text_chunks.clear()
            self.ready_event.clear()
            self.conversation_id = None
            self._pending_image = pending

        if old_proc is not None:
            self._terminate_proc_outside_lock(old_proc)
        self.start()

    def submit_image(self, image_path: Path) -> None:
        """Queue a screenshot for solving (latest-wins while busy or warming up)."""
        path = Path(image_path).resolve()
        should_start = False
        dispatch_now = False
        with self._lock:
            self._stopped = False
            self._pending_image = path
            alive = self._proc is not None and self._proc.poll() is None
            if not alive and not self._starting:
                should_start = True
            elif alive and self.ready_event.is_set() and not self._busy:
                dispatch_now = True

        if should_start:
            self.start()
            self._emit_status("反重力启动中，已排队最新截图...")
            return

        if dispatch_now:
            self._dispatch_pending()
        else:
            self._emit_status("已排队最新截图，等待当前任务完成...")

    def _dispatch_pending(self) -> None:
        with self._lock:
            if self._stopped or self._busy or self._pending_image is None:
                return
            proc = self._proc
            if proc is None or proc.poll() is not None or proc.stdin is None:
                return
            if not self.ready_event.is_set():
                return

            image_path = self._pending_image
            self._pending_image = None
            self._current_image = image_path
            self._current_text_chunks = []
            self._busy = True
            self._turn_started_at = time.monotonic()
            gen = self._generation

        if self.on_turn_start:
            try:
                self.on_turn_start(image_path)
            except Exception:
                pass
        self._emit_status("反重力正在分析截图...")

        prompt = SOLVER_PROMPT_TEMPLATE.format(image_path=str(image_path))
        payload = json.dumps(
            {"event": "user", "message": {"content": prompt}},
            ensure_ascii=False,
        )
        try:
            with self._lock:
                if gen != self._generation or self._proc is not proc or proc.stdin is None:
                    return
                proc.stdin.write(payload + "\n")
                proc.stdin.flush()
        except Exception as exc:
            with self._lock:
                if gen == self._generation:
                    self._busy = False
                    self._pending_image = image_path
                    old_proc = self._proc
                    self._proc = None
                else:
                    old_proc = None
            if old_proc is not None:
                self._terminate_proc_outside_lock(old_proc)
            self._emit_error(f"向反重力发送截图失败，正在自动重连：{exc}")
            self.start()

    def _read_stderr(self, proc: Any, gen: int) -> None:
        if proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                clean = line.strip()
                if not clean:
                    continue
                with self._lock:
                    if gen != self._generation:
                        return
                    self._stderr_tail.append(clean)
        except Exception:
            pass

    def _read_stdout(self, proc: Any, gen: int) -> None:
        if proc.stdout is None:
            return
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(evt, dict):
                    continue
                self._handle_event(evt, gen)
        except Exception as exc:
            with self._lock:
                active = (not self._stopped) and (gen == self._generation)
            if active:
                self._emit_error(f"读取反重力输出异常：{exc}")
        finally:
            self._handle_exit(proc, gen)

    def _handle_event(self, evt: dict[str, Any], gen: int) -> None:
        event_type = evt.get("event")

        if event_type == "init":
            conv_id = str(evt.get("conversation_id") or "")
            dispatch_after = False
            with self._lock:
                if gen != self._generation:
                    return
                self.conversation_id = conv_id
                self.ready_event.set()
                dispatch_after = (self._pending_image is not None) and (not self._busy)
            if self.on_ready:
                try:
                    self.on_ready(conv_id)
                except Exception:
                    pass
            if dispatch_after:
                self._dispatch_pending()
            return

        if event_type == "step_update":
            step = evt.get("step_update") or {}
            if not isinstance(step, dict):
                return
            step_type = step.get("step_type")
            state = step.get("state")
            if step_type == "tool" and state == "ACTIVE":
                tool_name = str(step.get("tool_name") or "")
                if tool_name in {"read_file", "view_file"}:
                    self._emit_status("反重力正在读取截图...")
                elif tool_name:
                    self._emit_status(f"反重力正在调用工具 {tool_name}...")
                return
            if step_type == "agent_response":
                delta = step.get("text_delta")
                if isinstance(delta, str) and delta:
                    with self._lock:
                        if gen != self._generation:
                            return
                        self._current_text_chunks.append(delta)
                    if self.on_delta:
                        try:
                            self.on_delta(delta)
                        except Exception:
                            pass
            return

        if event_type == "result":
            res = evt.get("result") or {}
            if not isinstance(res, dict):
                res = {}
            status = str(res.get("status") or "UNKNOWN")
            duration = res.get("duration_seconds")
            with self._lock:
                if gen != self._generation:
                    return
                emitted = "".join(self._current_text_chunks)
                fallback_resp = res.get("response")
                final_text = emitted if emitted.strip() else str(fallback_resp or "")
                if duration is None:
                    duration_s = max(0.0, time.monotonic() - self._turn_started_at)
                else:
                    duration_s = float(duration)
                self._busy = False
                self._current_image = None
                self._current_text_chunks.clear()
                self._turn_count += 1
                need_rotate = self._turn_count >= self.max_turns
                has_pending = self._pending_image is not None

            if self.on_done:
                try:
                    self.on_done(final_text, duration_s, status)
                except Exception:
                    pass

            if need_rotate:
                self._emit_status("会话轮数已达上限，正在后台刷新会话...")
                self.restart()
            elif has_pending:
                self._dispatch_pending()

    def _handle_exit(self, proc: Any, gen: int) -> None:
        with self._lock:
            if gen != self._generation:
                return
            stderr_thread = self._stderr_thread

        if stderr_thread is not None and stderr_thread is not threading.current_thread():
            stderr_thread.join(timeout=0.5)

        with self._lock:
            if gen != self._generation:
                return
            stopped = self._stopped
            was_busy = self._busy
            if was_busy and self._current_image is not None and self._pending_image is None:
                self._pending_image = self._current_image
            self._busy = False
            self._current_image = None
            self._proc = None
            self.ready_event.clear()
            err_tail = " | ".join(self._stderr_tail)
            ret = proc.poll()

        if stopped:
            return

        detail = f"（退出码 {ret}）" if ret is not None else ""
        if err_tail:
            detail += f" {err_tail[-240:]}"
        self._emit_error(f"反重力后台进程已退出{detail}，下次截屏时将自动重启。")

    def stop(self) -> None:
        """Terminate the persistent agy.exe process tree cleanly."""
        with self._lock:
            self._stopped = True
            self._generation += 1
            proc = self._proc
            self._proc = None
            self._starting = False
            self._busy = False
            self._pending_image = None
            self._current_image = None
            self.ready_event.clear()

        if proc is not None:
            self._terminate_proc_outside_lock(proc)

    @staticmethod
    def _terminate_proc_locked(proc: Any) -> None:
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
            pid = getattr(proc, "pid", None)
            if isinstance(pid, int) and pid > 0:
                _kill_process_tree(pid)

    @staticmethod
    def _terminate_proc_outside_lock(proc: Any) -> None:
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=2.0)
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass
        if proc.poll() is None:
            pid = getattr(proc, "pid", None)
            if isinstance(pid, int) and pid > 0:
                _kill_process_tree(pid)

    def _emit_status(self, message: str) -> None:
        if self.on_status:
            try:
                self.on_status(message)
            except Exception:
                pass

    def _emit_error(self, message: str) -> None:
        if self.on_error:
            try:
                self.on_error(message)
            except Exception:
                pass
