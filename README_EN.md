# Screen Q&A Assistant

[中文文档](README.md) | [MIT License](LICENSE)

A lightweight Windows dual-monitor desktop assistant for self-study and screen reading: silently watches **Monitor 1** with debounced change detection and streams structured answers on **Monitor 2** via a persistent local Antigravity CLI (`agy.exe` `stream-json`) worker.

---

## Key Features

- **Zero Intrusion on Monitor 1**: Reads frames in the background via Windows GDI (`PIL.ImageGrab`) without overlays, popups, screen flashes, or simulated mouse/keyboard input.
- **Debounced Frame-Change State Machine**: `ChangeDetector` compares `160×90` grayscale fingerprints (`INIT → IDLE → CHANGING → STABILIZING → TRIGGER`) and triggers only after the screen changes meaningfully and stays steady. By default, the bottom `6%` taskbar strip is masked out to prevent clock/tray false triggers.
- **Per-Monitor V2 DPI & Hotplug Support**: Enables DPI awareness before initializing Tk, creates the window hidden, and positions it on the secondary work area via Win32 `SetWindowPos` (correctly handling negative left/top coordinates and mixed DPI scaling). Automatically migrates when a secondary monitor is plugged in.
- **Persistent Warm CLI Worker**: `AgyWorker` keeps a single `agy.exe` process alive over NDJSON `stream-json` to eliminate per-question cold starts, uses a **latest-wins** queue while busy, and rotates the session automatically after `max_turns`.
- **Structured Streaming Viewer**: Highlights core answers, recognized prompts, step-by-step explanations, and fenced code blocks with font zoom, one-click copy, thumbnail preview, and a 40-item history sidebar.
- **Clean Packaging & Offline Verification**: Structured `src/` package layout, `pyproject.toml`, **29** offline unit tests, and Ubuntu + Windows GitHub Actions CI.

---

## Architecture

```mermaid
flowchart LR
    M1["Monitor 1\n(Windows GDI ImageGrab)"] --> DET["ChangeDetector\n160x90 Fingerprint + Debouncer"]
    DET -->|"TRIGGER (stable)"| CAP["save_capture()\nResize <=1920px + Rolling Prune"]
    CAP -->|"Local JPEG path"| WORKER["AgyWorker\nPersistent agy.exe (stream-json)"]
    WORKER -->|"NDJSON text_delta"| UI["DualScreenSolverApp\nMonitor 2 Tkinter GUI (Win32 Pos)"]
    UI -->|"History / Copy"| USER["Dual-Monitor Study & Review"]
```

---

## Repository Layout

```text
screen_qa_assistant/
├── app.py                          # Backward-compatible root launcher
├── pyproject.toml                  # Package metadata & console entry point
├── requirements.txt                # Runtime dependencies
├── 启动双屏解题助手.bat            # Silent Windows launcher (no console window)
├── 调试启动_带日志窗口.bat         # Debug Windows launcher (with console logs)
├── src/
│   └── screen_qa_assistant/
│       ├── __init__.py             # Public exports & version
│       ├── __main__.py             # python -m screen_qa_assistant entry point
│       ├── config.py               # Validated AppConfig & argparse CLI
│       ├── monitors.py             # DPI awareness, monitor sorting, crop & rolling save
│       ├── detector.py             # Frame-change & stability state machine
│       ├── agy_worker.py           # Persistent Antigravity CLI (stream-json) manager
│       ├── formatting.py           # Section tagging & history summary helpers
│       └── app.py                  # Tkinter GUI & background watch loop
├── tests/
│   ├── test_detector.py            # State machine & taskbar masking tests
│   ├── test_monitors.py            # Monitor sorting, negative coords, resize & prune tests
│   ├── test_agy_worker.py          # NDJSON streaming, queuing, rotation & crash tests
│   └── test_config_and_formatting.py # CLI validation, formatting & privacy self-check
├── .github/workflows/ci.yml        # Cross-platform CI (Ubuntu + Windows)
├── .gitignore                      # Ignores captures/ and local runtime artifacts
├── README.md                       # Chinese documentation
├── README_EN.md                    # English documentation
└── LICENSE                         # MIT License
```

---

## Requirements & Installation

1. **OS**: Windows 10 / 11 (dual displays in *Extend* mode recommended; all unit tests also run offline on Linux/macOS).
2. **Python**: Python `3.10+` with standard library `tkinter`.
3. **Antigravity CLI**: `agy.exe` installed and signed in (available on `PATH`, at `%LOCALAPPDATA%\agy\bin\agy.exe`, or via `AGY_EXECUTABLE`).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .
```

---

## Usage

### Launch on Windows
- **Silent mode**: Double-click [启动双屏解题助手.bat](启动双屏解题助手.bat)
- **Debug mode (with logs)**: Double-click [调试启动_带日志窗口.bat](调试启动_带日志窗口.bat)
- **CLI**:

```powershell
python app.py
# or
python -m screen_qa_assistant --model gemini-4-neon-medium --diff-threshold 4.0 --stable-seconds 1.8
# or after `pip install -e .`
screen-qa-assistant --no-watch
```

### CLI Options & Environment Variables

| Option / Env Var | Default | Description |
| --- | --- | --- |
| `--model` | `gemini-4-hydrogen-low` | Initial model ID (can also be switched live in the GUI) |
| `--diff-threshold` | `3.5` | Minimum frame change percentage (`0.1–100.0`) to trigger |
| `--stable-seconds` | `1.5` | Quiet dwell time (`0.1–30.0` s) before capturing |
| `--watch-interval` | `0.55` | Background polling interval in seconds (`0.1–10.0`) |
| `--max-turns` | `10` | Turns before automatic background session rotation |
| `--max-keep-captures` | `30` | Maximum local screenshots retained in `captures/` |
| `--captures-dir` | `<work-dir>/captures` | Custom local directory for rolling screenshots |
| `--agy-path` / `AGY_EXECUTABLE` | Auto-detect | Explicit path to `agy.exe` |
| `--no-watch` | Off | Start with automatic watching paused |
| `--no-worker` | Off | Skip pre-warming the background CLI worker at launch |
| `--no-ignore-taskbar` | Off | Include the bottom 6% taskbar strip in change detection |
| `--no-solve-on-start` | Off | Capture the first frame as baseline instead of solving immediately |

---

## Testing

Run the **29** offline unit tests (standard library `unittest`, zero live GUI/CLI dependencies, also `pytest`-compatible):

```powershell
python -m unittest discover -s tests -v
```

---

## Privacy & Intended Use

- **Local Rolling Captures**: Temporary screenshots are stored strictly locally under `captures/` (rolling cap of 30 files by default). [`.gitignore`](.gitignore) excludes `captures/` and image files so personal screen captures are never committed.
- **Transparent Desktop App**: Uses standard Windows GDI and Win32 APIs only. It contains **no** process hiding, anti-capture hooks, memory injection, or proctoring-bypass logic.
- **Intended Use**: Designed for self-study, exercise review, documentation reading, and dual-monitor productivity. Please follow all applicable academic and platform integrity policies.
