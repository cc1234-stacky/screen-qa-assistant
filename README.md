# Screen Q&A Assistant（双屏自动解题与屏幕问答助手）

[English Documentation](README_EN.md) | [MIT License](LICENSE)

面向 Windows 双屏学习与自测场景的轻量桌面效率工具：在**主屏**静默监听画面变化并防抖截屏，在**副屏**通过常驻后台的本地 Antigravity CLI（`agy.exe` `stream-json` 协议）实时流式展示结构化解答。

---

## 核心特性

- **主屏零干扰**：通过 Windows GDI（`PIL.ImageGrab`）在后台读取目标显示器画面，主屏无弹窗、无选框、无闪烁，不模拟鼠标点击或键盘输入。
- **防抖状态机触发**：基于 `160×90` 灰度指纹的 `ChangeDetector`（`INIT → IDLE → CHANGING → STABILIZING → TRIGGER`），仅在主屏内容变化超过阈值并静止稳定后才触发截屏；默认忽略底部 `6%` 任务栏区域，避免时钟与托盘图标跳动误触发。
- **副屏 DPI 感知与热插拔**：启动前启用 Per-Monitor V2 DPI 感知，先隐藏窗口再经由 Win32 `SetWindowPos` 定位到副屏工作区，原生兼容副屏位于左侧/上方（负坐标）以及不同缩放比例；单屏启动时顶部给出提示条，接入副屏后自动迁移。
- **常驻热启动 Worker**：`AgyWorker` 通过 NDJSON `stream-json` 与本地 `agy.exe` 保持长连接，避免逐题冷启动；繁忙期间采用 **Latest-Wins** 排队策略，达到轮次上限自动轮转会话释放上下文。
- **结构化流式阅读**：副屏自动高亮 `【核心答案】`、`【题干识别】`、`【解析步骤】` 与代码块，支持字号缩放、一键复制、缩略图预览及最近 40 条历史回看。
- **工程化与离线测试**：标准 `src/` 包结构、`pyproject.toml` 打包配置、29 项纯离线单元测试（含 Windows + Ubuntu 双平台 GitHub Actions CI）。

---

## 系统架构

```mermaid
flowchart LR
    M1["主屏画面\n(Windows GDI ImageGrab)"] --> DET["ChangeDetector\n灰度指纹 + 防抖状态机"]
    DET -->|"TRIGGER (稳定后)"| CAP["save_capture()\n缩放 ≤1920px + 滚动保留"]
    CAP -->|"本地 JPEG 路径"| WORKER["AgyWorker\n常驻 agy.exe (stream-json)"]
    WORKER -->|"NDJSON text_delta"| UI["DualScreenSolverApp\n副屏 Tkinter 界面 (Win32 定位)"]
    UI -->|"历史记录 / 一键复制"| USER["副屏阅读与复盘"]
```

---

## 目录结构

```text
screen_qa_assistant/
├── app.py                          # 根目录兼容启动入口
├── pyproject.toml                  # 包元数据与 CLI 入口点 (screen-qa-assistant)
├── requirements.txt                # 运行依赖清单
├── 启动双屏解题助手.bat            # Windows 无黑框静默启动脚本
├── 调试启动_带日志窗口.bat         # Windows 带终端日志排查启动脚本
├── src/
│   └── screen_qa_assistant/
│       ├── __init__.py             # 公共导出与版本号
│       ├── __main__.py             # python -m screen_qa_assistant 入口
│       ├── config.py               # AppConfig 参数校验与 argparse CLI
│       ├── monitors.py             # Per-Monitor DPI、多屏枚举、裁剪与滚动保存
│       ├── detector.py             # 帧变化检测与防抖触发状态机
│       ├── agy_worker.py           # 常驻 Antigravity CLI (stream-json) 进程管理
│       ├── formatting.py           # 回答分区高亮分类与历史摘要
│       └── app.py                  # 副屏 Tkinter GUI 与监听主循环
├── tests/
│   ├── test_detector.py            # 状态机与任务栏过滤单测
│   ├── test_monitors.py            # 多屏排序、负坐标定位、缩放与轮转单测
│   ├── test_agy_worker.py          # NDJSON 流式解析、排队、轮转与异常恢复单测
│   └── test_config_and_formatting.py # CLI 配置校验、文本高亮与仓库隐私自检
├── .github/workflows/ci.yml        # Ubuntu + Windows 跨平台 CI
├── .gitignore                      # 默认忽略 captures/ 与本地临时文件
├── README.md                       # 中文说明
├── README_EN.md                    # English README
└── LICENSE                         # MIT License
```

---

## 环境要求与安装

### 前置条件
1. **操作系统**：Windows 10 / 11（推荐双屏，Windows 显示模式设为「扩展」；核心逻辑单测支持 Linux/macOS 离线运行）。
2. **Python**：Python `3.10+`（需自带标准库 `tkinter`）。
3. **Antigravity CLI**：本机已安装并登录 `agy.exe`（位于系统 `PATH`、`%LOCALAPPDATA%\agy\bin\agy.exe`，或通过环境变量 `AGY_EXECUTABLE` 指定）。

### 安装依赖

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .
```

---

## 快速使用

### 方式一：双击脚本（推荐日常使用）
- 双击 [启动双屏解题助手.bat](启动双屏解题助手.bat)：静默无黑框启动。
- 双击 [调试启动_带日志窗口.bat](调试启动_带日志窗口.bat)：带控制台窗口启动，便于查看错误日志。

> 两个启动脚本按 `.venv` → `py -3` → `python` 的顺序自动查找 Python，无需手动硬编码本地路径，并支持向后透传命令行参数。

### 方式二：命令行启动

```powershell
# 兼容根目录脚本
python app.py

# 或作为模块运行
python -m screen_qa_assistant

# 或 pip install -e . 后直接调用命令
screen-qa-assistant --model gemini-4-neon-medium --diff-threshold 4.0 --stable-seconds 1.8
```

### 常用 CLI 参数与环境变量

| 参数 / 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `--model` | `gemini-4-hydrogen-low` | 指定初始模型 ID（亦可在界面下拉框实时切换） |
| `--diff-threshold` | `3.5` | 画面变化触发阈值（百分比 `0.1–100.0`） |
| `--stable-seconds` | `1.5` | 变化后需保持静止的秒数（`0.1–30.0`） |
| `--watch-interval` | `0.55` | 后台采样间隔秒数（`0.1–10.0`） |
| `--max-turns` | `10` | 达到该问答轮数后自动后台刷新会话 |
| `--max-keep-captures` | `30` | `captures/` 目录滚动保留的最大截图数量 |
| `--captures-dir` | `<work-dir>/captures` | 自定义本地临时截图目录 |
| `--agy-path` / `AGY_EXECUTABLE` | 自动探测 | 显式指定 `agy.exe` 路径 |
| `--no-watch` | 关闭 | 启动时暂停自动监听，仅在点击「立即截屏解题」时触发 |
| `--no-worker` | 关闭 | 启动时不预热后台引擎 |
| `--no-ignore-taskbar` | 关闭 | 不忽略屏幕底部 6% 任务栏区域 |
| `--no-solve-on-start` | 关闭 | 以首帧作为基线，不立即对当前画面解题 |

---

## 模型与界面调优建议

| 界面选项 | 模型 ID | 适用场景 |
| --- | --- | --- |
| Hydrogen 极速 (推荐日常) | `gemini-4-hydrogen-low` | 选择题、常规问答、日常快速刷题 |
| Hydrogen 均衡 | `gemini-4-hydrogen-medium` | 速度与准确度兼顾 |
| Neon 强推理 (难题/数学/算法) | `gemini-4-neon-medium` | 高数推导、复杂算法与压轴题 |
| Neon 深度推理 | `gemini-4-neon-high` | 深度多步推理，耗时相对更长 |

- **滚屏过于敏感**：适当调高「变化阈值」（如 `5.0%–7.0%`）或增加「稳定等待」（如 `2.0s`）。
- **小字切题未触发**：适当调低「变化阈值」（如 `2.0%–2.5%`）。
- **单屏使用**：即使暂未接入副屏也可启动，接入第二块屏幕后窗口会在 5 秒内自动迁移，或点击顶部「刷新屏幕并移至副屏」。

---

## 运行单元测试

本项目包含 **29 项离线单元测试**（基于标准库 `unittest`，无需真实显示器、Tkinter 窗口或 `agy.exe`，同时兼容 `pytest`）：

```powershell
python -m unittest discover -s tests -v
```

测试覆盖：
- `tests/test_detector.py`：`ChangeDetector` 状态流转、防抖计时重置、任务栏忽略与 `mark_solved` 抑制。
- `tests/test_monitors.py`：多显示器主副屏排序、负坐标副屏窗口居中、裁剪边界钳位、宽图缩放与旧截图滚动清理。
- `tests/test_agy_worker.py`：CLI 路径解析、NDJSON `stream-json` 流式增量拼接、无 delta 兜底、Latest-Wins 排队、达到 `max_turns` 自动轮转、异常退出保护与模型切换。
- `tests/test_config_and_formatting.py`：CLI 参数解析、边界校验、历史标题摘要、分区语法高亮分类及仓库隐私/路径防泄露自检。

---

## 隐私、数据留存与合规说明

- **本地截图与隐私保护**：运行时的临时截图仅保存在本地 `captures/` 目录（默认滚动保留最新 30 张，超限自动删除）。[`.gitignore`](.gitignore) 已默认屏蔽 `captures/` 及所有常见图片格式，请勿手动强制提交个人截图。
- **零侵入设计**：本工具为标准普通桌面软件，使用公开的 Windows GDI 与 Win32 窗口定位 API，**不包含**任何隐藏进程、反截屏、内存注入或绕过监考机制的功能。
- **适用场景**：仅面向个人自学、习题复盘、技术文档阅读与双屏效率辅助；请自觉遵守所在机构或平台的考试与学术诚信规范。

---

## 常见问题排查

1. **提示找不到 `agy.exe`**：确认 Antigravity CLI 已安装并在终端可执行 `agy --version`；或设置环境变量 `AGY_EXECUTABLE` / 通过 `--agy-path` 指定绝对路径。
2. **双击 `.bat` 闪退**：改用 [调试启动_带日志窗口.bat](调试启动_带日志窗口.bat) 查看报错，常见原因为未安装 `Pillow`、`numpy` 或 `pywin32`。
3. **副屏坐标偏移或字体发虚**：确保 Windows 显示设置处于「扩展」模式；程序会在创建窗口前自动开启 Per-Monitor V2 DPI 感知，切换缩放后可点击「刷新屏幕」。
