"""Offline unit tests for AgyWorker stream-json lifecycle, queuing, and rotation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from screen_qa_assistant.agy_worker import AgyWorker, find_agy_executable


class _FakePipe:
    """Thread-safe iterable pipe mimicking subprocess stdout/stderr."""

    def __init__(self) -> None:
        self._q: queue.Queue[str | None] = queue.Queue()

    def push_line(self, line: str) -> None:
        self._q.put(line)

    def push_json(self, obj: dict) -> None:
        self.push_line(json.dumps(obj, ensure_ascii=False) + "\n")

    def close(self) -> None:
        self._q.put(None)

    def __iter__(self):
        while True:
            item = self._q.get()
            if item is None:
                break
            yield item


class _FakeStdin:
    """Captures NDJSON lines written by AgyWorker."""

    def __init__(self, on_write=None, on_close=None) -> None:
        self.lines: list[str] = []
        self.closed = False
        self._on_write = on_write
        self._on_close = on_close

    def write(self, data: str) -> int:
        if self.closed:
            raise OSError("stdin closed")
        self.lines.append(data)
        if self._on_write is not None:
            self._on_write(data)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True
        if self._on_close is not None:
            self._on_close()


class _FakePopen:
    """Controllable fake subprocess for deterministic AgyWorker testing."""

    def __init__(self, cmd: list[str], on_stdin=None) -> None:
        self.cmd = list(cmd)
        self.pid = 0  # Avoids os.kill / taskkill in unit tests
        self.stdout = _FakePipe()
        self.stderr = _FakePipe()
        self.stdin = _FakeStdin(on_write=on_stdin, on_close=lambda: self.finish(0))
        self._returncode: int | None = None
        self._done_evt = threading.Event()

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self.finish(0)

    def wait(self, timeout: float | None = None) -> int:
        self._done_evt.wait(timeout=timeout)
        return 0 if self._returncode is None else self._returncode

    def finish(self, code: int = 0) -> None:
        if self._returncode is None:
            self._returncode = code
            self.stdout.close()
            self.stderr.close()
            self._done_evt.set()


class TestAgyWorker(unittest.TestCase):
    def test_find_agy_executable_explicit_and_env_priority(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            explicit = Path(tmp) / "custom_agy.exe"
            explicit.write_text("stub", encoding="utf-8")
            env_bin = Path(tmp) / "env_agy.exe"
            env_bin.write_text("stub", encoding="utf-8")

            with patch.dict(os.environ, {"AGY_EXECUTABLE": str(env_bin)}, clear=False):
                self.assertEqual(find_agy_executable(explicit), explicit)
                self.assertEqual(find_agy_executable(None), env_bin)

    def test_find_agy_executable_missing_raises_file_not_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist.exe"
            with self.assertRaises(FileNotFoundError):
                find_agy_executable(missing)

            with (
                patch.dict(os.environ, {"AGY_EXECUTABLE": "", "LOCALAPPDATA": tmp}, clear=False),
                patch("screen_qa_assistant.agy_worker.shutil.which", return_value=None),
            ):
                with self.assertRaises(FileNotFoundError):
                    find_agy_executable(None)

    def test_worker_streams_deltas_and_completes_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "agy.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            img_path = Path(tmp) / "q1.jpg"
            img_path.write_bytes(b"jpg")

            procs: list[_FakePopen] = []
            ready_ids: list[str] = []
            statuses: list[str] = []
            deltas: list[str] = []
            done_events: list[tuple[str, float, str]] = []
            done_signal = threading.Event()

            def on_stdin(raw: str) -> None:
                proc = procs[-1]
                payload = json.loads(raw)
                self.assertEqual(payload["event"], "user")
                self.assertIn(str(img_path.resolve()), payload["message"]["content"])
                proc.stdout.push_json(
                    {
                        "event": "step_update",
                        "step_update": {"step_type": "tool", "state": "ACTIVE", "tool_name": "read_file"},
                    }
                )
                proc.stdout.push_json(
                    {
                        "event": "step_update",
                        "step_update": {"step_type": "agent_response", "text_delta": "【核心答案】\n"},
                    }
                )
                proc.stdout.push_json(
                    {
                        "event": "step_update",
                        "step_update": {"step_type": "agent_response", "text_delta": "选 B"},
                    }
                )
                proc.stdout.push_json(
                    {
                        "event": "result",
                        "result": {"status": "SUCCESS", "duration_seconds": 1.25},
                    }
                )

            def factory(cmd, **_kwargs):
                p = _FakePopen(cmd, on_stdin=on_stdin)
                procs.append(p)
                p.stdout.push_json({"event": "init", "conversation_id": "conv-12345678"})
                return p

            worker = AgyWorker(
                work_dir=Path(tmp),
                agy_path=fake_exe,
                popen_factory=factory,
                on_ready=ready_ids.append,
                on_status=statuses.append,
                on_delta=deltas.append,
                on_done=lambda text, dur, st: (done_events.append((text, dur, st)), done_signal.set()),
            )
            try:
                worker.start()
                self.assertTrue(worker.ready_event.wait(timeout=3.0))
                worker.submit_image(img_path)
                self.assertTrue(done_signal.wait(timeout=3.0))

                self.assertEqual(ready_ids, ["conv-12345678"])
                self.assertEqual(deltas, ["【核心答案】\n", "选 B"])
                self.assertEqual(done_events, [("【核心答案】\n选 B", 1.25, "SUCCESS")])
                self.assertTrue(any("读取截图" in s for s in statuses))
                self.assertEqual(worker.turn_count, 1)
            finally:
                worker.stop()

    def test_worker_uses_result_response_fallback_when_no_deltas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "agy.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            img_path = Path(tmp) / "q2.jpg"
            img_path.write_bytes(b"jpg")

            procs: list[_FakePopen] = []
            results: list[str] = []
            done_signal = threading.Event()

            def on_stdin(_raw: str) -> None:
                procs[-1].stdout.push_json(
                    {
                        "event": "result",
                        "result": {"status": "SUCCESS", "response": "【状态】当前屏幕未检测到明确题目。"},
                    }
                )

            def factory(cmd, **_kwargs):
                p = _FakePopen(cmd, on_stdin=on_stdin)
                procs.append(p)
                p.stdout.push_json({"event": "init", "conversation_id": "conv-fallback"})
                return p

            worker = AgyWorker(
                work_dir=Path(tmp),
                agy_path=fake_exe,
                popen_factory=factory,
                on_done=lambda text, _dur, _st: (results.append(text), done_signal.set()),
            )
            try:
                worker.submit_image(img_path)
                self.assertTrue(done_signal.wait(timeout=3.0))
                self.assertEqual(results, ["【状态】当前屏幕未检测到明确题目。"])
            finally:
                worker.stop()

    def test_worker_latest_wins_queue_while_busy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "agy.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            img1 = Path(tmp) / "1.jpg"
            img2 = Path(tmp) / "2.jpg"
            img3 = Path(tmp) / "3.jpg"
            for p in (img1, img2, img3):
                p.write_bytes(b"jpg")

            procs: list[_FakePopen] = []
            started: list[Path] = []
            first_started = threading.Event()
            second_done = threading.Event()
            done_count = 0

            def factory(cmd, **_kwargs):
                p = _FakePopen(cmd)
                procs.append(p)
                p.stdout.push_json({"event": "init", "conversation_id": "conv-queue"})
                return p

            def on_turn_start(path: Path) -> None:
                started.append(path)
                if len(started) == 1:
                    first_started.set()

            def on_done(_text: str, _dur: float, _st: str) -> None:
                nonlocal done_count
                done_count += 1
                if done_count == 2:
                    second_done.set()

            worker = AgyWorker(
                work_dir=Path(tmp),
                agy_path=fake_exe,
                popen_factory=factory,
                on_turn_start=on_turn_start,
                on_done=on_done,
            )
            try:
                worker.start()
                self.assertTrue(worker.ready_event.wait(timeout=3.0))

                worker.submit_image(img1)
                self.assertTrue(first_started.wait(timeout=3.0))

                # Submit img2 then img3 while turn 1 is still active: img3 must overwrite img2.
                worker.submit_image(img2)
                worker.submit_image(img3)

                procs[0].stdout.push_json({"event": "result", "result": {"status": "SUCCESS", "response": "r1"}})
                # Wait briefly for turn 2 dispatch then finish turn 2.
                deadline = threading.Event()
                for _ in range(50):
                    if len(started) == 2:
                        break
                    deadline.wait(0.02)
                self.assertEqual(len(started), 2)
                procs[0].stdout.push_json({"event": "result", "result": {"status": "SUCCESS", "response": "r3"}})
                self.assertTrue(second_done.wait(timeout=3.0))

                self.assertEqual(started, [img1.resolve(), img3.resolve()])
            finally:
                worker.stop()

    def test_worker_rotates_session_when_max_turns_reached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "agy.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            img = Path(tmp) / "q.jpg"
            img.write_bytes(b"jpg")

            procs: list[_FakePopen] = []
            second_proc_ready = threading.Event()

            def on_stdin(_raw: str) -> None:
                procs[-1].stdout.push_json({"event": "result", "result": {"status": "SUCCESS", "response": "ok"}})

            def factory(cmd, **_kwargs):
                idx = len(procs) + 1
                p = _FakePopen(cmd, on_stdin=on_stdin)
                procs.append(p)
                p.stdout.push_json({"event": "init", "conversation_id": f"conv-{idx}"})
                return p

            def on_ready(conv_id: str) -> None:
                if conv_id == "conv-2":
                    second_proc_ready.set()

            worker = AgyWorker(
                work_dir=Path(tmp),
                max_turns=1,
                agy_path=fake_exe,
                popen_factory=factory,
                on_ready=on_ready,
            )
            try:
                worker.start()
                self.assertTrue(worker.ready_event.wait(timeout=3.0))
                worker.submit_image(img)
                self.assertTrue(second_proc_ready.wait(timeout=3.0))
                self.assertEqual(len(procs), 2)
            finally:
                worker.stop()

    def test_worker_handles_unexpected_exit_and_preserves_inflight_image(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "agy.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            img = Path(tmp) / "crash.jpg"
            img.write_bytes(b"jpg")

            procs: list[_FakePopen] = []
            errors: list[str] = []
            err_evt = threading.Event()
            turn_started = threading.Event()

            def factory(cmd, **_kwargs):
                p = _FakePopen(cmd)
                procs.append(p)
                p.stdout.push_json({"event": "init", "conversation_id": "conv-crash"})
                return p

            worker = AgyWorker(
                work_dir=Path(tmp),
                agy_path=fake_exe,
                popen_factory=factory,
                on_turn_start=lambda _p: turn_started.set(),
                on_error=lambda msg: (errors.append(msg), err_evt.set()),
            )
            try:
                worker.start()
                self.assertTrue(worker.ready_event.wait(timeout=3.0))
                worker.submit_image(img)
                self.assertTrue(turn_started.wait(timeout=3.0))

                procs[0].stderr.push_line("fatal boom\n")
                procs[0].finish(code=2)
                self.assertTrue(err_evt.wait(timeout=3.0))
                self.assertFalse(worker.is_alive)
                self.assertFalse(worker.is_busy)
                self.assertIn("退出码 2", errors[-1])
                self.assertIn("fatal boom", errors[-1])
            finally:
                worker.stop()

    def test_worker_restart_switches_model_and_stop_terminates_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "agy.exe"
            fake_exe.write_text("stub", encoding="utf-8")

            procs: list[_FakePopen] = []
            second_ready = threading.Event()

            def factory(cmd, **_kwargs):
                p = _FakePopen(cmd)
                procs.append(p)
                p.stdout.push_json({"event": "init", "conversation_id": f"conv-{len(procs)}"})
                return p

            worker = AgyWorker(
                work_dir=Path(tmp),
                model="gemini-4-hydrogen-low",
                agy_path=fake_exe,
                popen_factory=factory,
                on_ready=lambda cid: second_ready.set() if cid == "conv-2" else None,
            )
            worker.start()
            self.assertTrue(worker.ready_event.wait(timeout=3.0))

            worker.restart(model="gemini-4-neon-medium")
            self.assertTrue(second_ready.wait(timeout=3.0))
            self.assertIn("gemini-4-neon-medium", procs[-1].cmd)

            worker.stop()
            self.assertFalse(worker.is_alive)


if __name__ == "__main__":
    unittest.main()
