# Freefall for Windows

**Freefall for Windows** 是开源语音 + 屏幕 AI 助手（基于 MIT 协议由 [`walidboulanouar/freefall`](https://github.com/walidboulanouar/freefall) 深度适配 Windows 10/11）。支持自选模型（OpenRouter、OpenAI、Anthropic、Google Gemini、DeepSeek 或本地 Ollama / LM Studio，以及零密钥离线 Demo），集成了原生 Rust Windows 客户端（`Windows.Graphics.Capture` 采图、UI Automation、低级键盘/鼠标急停钩子）、**全屏点击穿透透明教学覆盖层**与 **PySide6 Windows 桌面伴侣应用**。

**Freefall for Windows** adapts the open-source voice + screen agent [`walidboulanouar/freefall`](https://github.com/walidboulanouar/freefall) (MIT License) into a complete Windows 10/11 desktop companion application backed by the native Rust `freefall-windows` client (`Windows.Graphics.Capture`, UI Automation, `ShellExecuteW` launcher, and low-level emergency-stop hooks) plus a click-through transparent screen overlay.

<a href="https://github.com/FelixJiashengFu/freefall-windows#start-of-content" title="打开仓库后，点击右上角的 Star"><img src=".github/star-zh.svg" width="182" height="36" alt="在 GitHub 点星 · freefall-windows"></a>

---

## 核心特性 / Features

| 能力 / Feature | 中文说明 | English Description |
|---|---|---|
| **四种安全模式 / 4 Modes** | **Dry-run 演练**（默认，只规划不操作）· **Guide 教学**（透明屏幕覆盖层画框/箭头/步骤徽章/答疑卡片，永不点击）· **Background 后台**（绑定单应用，通过 UI Automation 后台操作，不抢鼠标）· **Drive 接管**（需弹窗明确授权，`SendInput` 真实键鼠操作） | **Dry-run** (default; plans only) · **Guide** (click-through screen overlay with boxes, arrows, step badges, answer cards; never acts) · **Background** (Private app via UI Automation; pointer stays put) · **Drive** (explicit consent modal; real `SendInput`) |
| **Private 单应用隐私模式** | 通过 `Windows.Graphics.Capture` 仅采集所选目标应用的窗口，遮挡或未启动时 Fail-Closed；自动屏蔽所有密码输入框内容与坐标绘制 | Per-window `Windows.Graphics.Capture` bound to PID + process start time; fails closed; password fields are never read, listed, or drawn over |
| **安全应用启动 / Safe Launcher** | 支持 `open "Notepad"` / `open "Downloads"` 等命令，拒绝 URL 协议与 Shell 元字符 | Supports `open "Notepad"` / `open "Downloads"` via `ShellExecuteW`, rejecting URL schemes and shell metacharacters |
| **DPAPI 密钥加密** | API Key 使用当前用户的 Windows DPAPI（`CryptProtectData`）加密存储于 `%LOCALAPPDATA%\Freefall\keys.dpapi`（原子写入 + 损坏自动备份为 `.corrupt`），磁盘无明文；保存后自动检测指纹变化并热重启本地 `freefall serve` | API keys encrypted per-user with Windows DPAPI (`%LOCALAPPDATA%\Freefall\keys.dpapi`, atomic write + `.corrupt` backup), never plaintext on disk; saving keys or local endpoints hot-restarts `freefall serve` |
| **安全护栏加固 / Hardened Safety** | 支持检测 `%COMSPEC%` / `$env:ComSpec` / 脱字符 / 反引号 / 变量拆分 / `-EncodedCommand` 等 Windows Shell 混淆绕过；连续 3 轮所有命令被拒自动中止；`SendInput` 15 ms 逐字节奏防止 Win11 记事本漏字/重字 | Blocks Windows shell obfuscation (`%COMSPEC%`, carets, backticks, split vars, `-EncodedCommand`); stops after 3 fully-refused turns; 15 ms paced `SendInput` prevents dropped/duplicated chars in Win11 Notepad |
| **桌面体验增强 / Companion UX** | 实时显示共享范围与 UIPI 管理员窗口 `Esc×2` 提示；`freefall doctor` 后台异步运行不卡界面；覆盖层退场渐隐且容错异常坐标；日志 5 MiB 自动轮转，支持一键复制/清空时间线与首句语音队列缓冲 | Live disclosure & UIPI warning; non-blocking background `freefall doctor`; smooth overlay fade-out with NaN-safe coords; 5 MiB `brain.log` rotation, timeline copy/clear, and cold-start audio queueing |
| **语音推按说话 / Push-to-Talk** | 24 kHz 单声道 PCM16 麦克风输入，默认全局热键 **`Ctrl+Alt+Space`**（避开中文输入法 `Ctrl+Space` 冲突，可在设置中更换） | 24 kHz mono PCM16 push-to-talk audio; default global hotkey **`Ctrl+Alt+Space`** (avoids Windows IME `Ctrl+Space` conflicts) |
| **一键急停 / Killswitch** | 任何模式下**连按两次 `Esc`**（1 秒内）立即停止一切操作并释放所有按住的键；**单按 `Esc`** 清除 Guide 屏幕标注 | Press **`Esc` twice** within 1 s to emergency-stop everything and release held keys; single **`Esc`** clears Guide overlay drawings |

---

## 快速安装与启动 / Quick Install & Launch

### 环境要求 / Prerequisites
- **Windows 10 (1903+) / Windows 11**
- **Python 3.11+**（推荐 [uv](https://docs.astral.sh/uv/)）
- **Rust 工具链**（`cargo` + Visual Studio C++ Build Tools / MSVC，用于本地编译 `freefall-windows.exe`）

### 一键安装与构建 / One-Step Install

```powershell
git clone https://github.com/FelixJiashengFu/freefall-windows.git
cd freefall-windows
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -CreateShortcut
```

### 启动桌面伴侣应用 / Launch Desktop App

- 直接双击仓库根目录下的 **`Freefall.cmd`**（或桌面快捷方式 `Freefall`）
- 或通过命令行启动：

```powershell
.\Freefall.cmd                                                              # 无控制台窗口启动（双击可用） / GUI launch
powershell -ExecutionPolicy Bypass -File .\scripts\start-freefall.ps1 -Console  # 带控制台日志输出 / With console logs
.\.venv\Scripts\freefall-app.exe                                            # 通过虚拟环境脚本启动 / Entry point
```

首次运行会弹出**隐私与安全提示弹窗**，支持一键选择 **离线 Demo（无需 API Key）** 体验，或前往设置配置 OpenRouter / OpenAI / Anthropic / Gemini / DeepSeek / 本地 Ollama。

---

## 命令行工具 / CLI Usage

除了桌面应用，你也可以直接运行底层 CLI：

```powershell
# 环境与权限体检 / Check environment, displays, keys, microphone
.\.venv\Scripts\python.exe -m freefall.cli doctor

# 终端无键鼠离线 Dry-run 演示 / Terminal offline dry-run demo
.\.venv\Scripts\python.exe -m freefall.cli run --provider fake:demo --decider local --text "show me a dry run"

# 枚举当前可见 Windows 窗口 / List visible windows as JSON
.\clients\target\release\freefall-windows.exe --list-windows

# 直接运行 Rust 客户端（默认 dry-run） / Run Rust Windows client
.\clients\target\release\freefall-windows.exe --mode dry-run --text "show me a dry run"
```

---

## 架构概览 / Architecture

```text
Freefall Desktop App (src/freefall/desktop/, PySide6)
  ├── MainWindow + SettingsDialog + ConfirmDialog + OnboardingDialog
  ├── OverlayWindow (click-through transparent virtual-desktop QPainter overlay)
  ├── KeyStore (Windows DPAPI CryptProtectData -> %LOCALAPPDATA%\Freefall\keys.dpapi)
  ├── PushToTalkRecorder (24 kHz mono PCM16) + GlobalHotkeyFilter (Ctrl+Alt+Space)
  ├── BrainManager ──► python -m freefall.cli serve (ws://127.0.0.1:8765/v1/session)
  └── ClientBridge ──► freefall-windows.exe --stdio (JSON-lines)
                         ├── clients/core: protocol v1, session, privacy, lines, bridge
                         └── clients/windows: WGC capture, UIA, SendInput/PostMessage, ShellExecuteW, LL hooks
```

---

## 隐私与 Windows 权限注意事项 / Privacy & Security Disclosures

1. **屏幕与语音发送范围**：运行任务时，全屏画面（或 Private 模式下仅目标应用的窗口）、无障碍文本（**密码框始终跳过**）和按住说话时的语音会发送至你配置的模型提供商；选用内置 **Demo** 或本地 **Ollama / LM Studio** 时数据不出本机。
2. **管理员权限窗口限制**：由于 Windows UIPI 安全隔离，当焦点位于“以管理员身份运行”的窗口时，普通权限的 `freefall-windows` 全局钩子无法收到 `Esc×2` 急停信号；请先点击普通窗口或关闭管理员窗口。
3. **协议一致性**：客户端与 Brain 严格遵循 `protocol/freefall-protocol.v1.json` 规范。

---

## 开发与测试 / Development & Testing

```powershell
# Python & 桌面伴侣测试（含协议校验、DPAPI 加密与 --stdio 端到端测试）
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest

# Rust 工作区与协议校验测试（--locked）
$env:FREEFALL_PYTHON = "$PWD\.venv\Scripts\python.exe"
cargo test --manifest-path clients\Cargo.toml --locked --workspace

# 真实 Windows 11 桌面端到端测试（屏幕采集 + UIA + 钩子 + Drive 释放）
$env:FREEFALL_WINDOWS_E2E = "1"
cargo test --manifest-path clients\Cargo.toml --locked -p freefall-windows --test e2e_windows
```

---

## 开源许可与致谢 / License & Attribution

- 本仓库保留上游 [`walidboulanouar/freefall`](https://github.com/walidboulanouar/freefall) 的完整 Git 提交历史与 **[MIT License](LICENSE)**。
- 上游项目原版支持 macOS 14+ 与实验性多平台客户端核心；本仓库在其基础上补全了 Windows 10/11 Python/Rust 运行时修复、WinRT 跨线程 MTA 生命周期修复、应用启动器、屏幕绘图协议支持与原生 PySide6 Windows 桌面伴侣应用。
