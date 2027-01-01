# Freefall for Windows

**Freefall for Windows** 是开源语音 + 屏幕 AI 助手，基于 MIT 协议的 Freefall 项目适配 Windows 10/11。它由 Python Brain、PySide6 Windows 桌面伴侣应用和原生 Rust Windows 客户端组成。**桌面应用与 Brain 仍需从源码构建；带标签的 GitHub Releases 提供预构建的原生 Windows 客户端（`Freefall-windows-x64.exe`），但暂不提供 Windows MSI/桌面安装包。**

**Freefall for Windows** is an open-source voice-and-screen computer-use agent for Windows 10/11, adapted from the MIT-licensed Freefall project. It combines a Python brain, a PySide6 Windows desktop companion, and a native Rust Windows client. **The desktop app and brain still build from source; tagged GitHub Releases include the prebuilt native Windows client (`Freefall-windows-x64.exe`), but no Windows MSI/desktop installer is published yet.**

[文档 / Docs](https://felixjiashengfu.github.io/freefall-windows/) · [Releases](https://github.com/FelixJiashengFu/freefall-windows/releases) · [文档源文件 / Docs source](docs/index.html) · [安全政策 / Security](SECURITY.md) · [贡献 / Contributing](CONTRIBUTING.md) · [License](LICENSE)

<a href="https://github.com/FelixJiashengFu/freefall-windows#start-of-content" title="打开仓库后，点击右上角的 Star"><img src=".github/star-zh.svg" width="182" height="36" alt="在 GitHub 点星 · freefall-windows"></a>

---

## 当前状态 / Status

- **发布版本 / Releases.** 带标签的 GitHub Releases 提供预构建的原生 Windows 客户端（`Freefall-windows-x64.exe`）、macOS DMG、Linux AppImage、校验和与 SBOM；桌面应用和 Brain 仍需按下方步骤从源码安装。MSI/桌面安装包尚未发布；[`clients/windows/packaging/build-msi.ps1`](clients/windows/packaging/build-msi.ps1) 是未来的打包脚本，不是当前下载入口。 / Tagged GitHub Releases include the prebuilt native Windows client (`Freefall-windows-x64.exe`), a macOS DMG, a Linux AppImage, checksums and an SBOM; the desktop app and brain still install from source below. No MSI/desktop installer is published yet; [`clients/windows/packaging/build-msi.ps1`](clients/windows/packaging/build-msi.ps1) is future packaging, not a current download.
- Windows 桌面应用与原生客户端仍在开发中。CI 在 Windows runner 上运行 Python/桌面测试、Rust 客户端测试，以及桌面端到端测试（屏幕采集、UI Automation、钩子）。 / The desktop app and native client are under active development. CI runs the Python/desktop tests, Rust client tests and the Windows end-to-end suite on a Windows runner.
- Windows 上有些 Python 测试因断言 POSIX 文件权限或 macOS 快捷键而被跳过，见 `tests/conftest.py`；原生客户端有独立的 Windows 端到端测试。 / Some Python tests are skipped on Windows where they assert POSIX file modes or macOS shortcuts (`tests/conftest.py`); the native client has its own Windows end-to-end suite.

## 下载发布版本 / Download a release

[GitHub Releases](https://github.com/FelixJiashengFu/freefall-windows/releases) 提供 `Freefall-windows-x64.exe`（原生 Windows 客户端）、macOS DMG、Linux AppImage、`SHA256SUMS` 与 SPDX SBOM；源码压缩包由 GitHub 自动附带。原生客户端仍需要一个正在运行的 Brain（桌面应用会自动启动，或按下面步骤从源码安装/启动 `freefall serve`），且该 Windows 可执行文件尚未代码签名，首次运行可能出现 SmartScreen 提示。要获得完整桌面伴侣与 Voice/Guide 体验，请按下一节从源码安装。 / GitHub Releases provide `Freefall-windows-x64.exe` (the native Windows client), a macOS DMG, a Linux AppImage, `SHA256SUMS` and an SPDX SBOM; GitHub also attaches source archives automatically. The native client still needs a running brain (the desktop app starts one, or run `freefall serve` after the source install below), and the Windows executable is unsigned, so SmartScreen may warn on first launch. For the full desktop companion and Voice/Guide experience, install from source as described next.

## 快速开始 / Quick start

环境要求 / Prerequisites：

- Windows 10 或 Windows 11（64 位） / Windows 10 or Windows 11, 64-bit
- Python 3.11+ 或 [uv](https://docs.astral.sh/uv/) / Python 3.11+ or uv
- [Rust](https://rustup.rs) 工具链（`cargo`）与 Visual Studio C++ Build Tools（MSVC） / Rust toolchain and MSVC build tools
- Git

```powershell
git clone https://github.com/FelixJiashengFu/freefall-windows.git
cd freefall-windows
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -CreateShortcut
```

脚本会创建 `.venv`、安装 `.[voice,desktop]`、用 Cargo 构建 `clients\target\release\freefall-windows.exe`（release、locked）、运行 `freefall doctor`，并在传入 `-CreateShortcut` 时创建桌面快捷方式。它不会系统级安装，也不会把目录加入 `PATH`。 / The script creates `.venv`, installs `.[voice,desktop]`, builds the native client with Cargo (release, locked), runs `freefall doctor`, and with `-CreateShortcut` writes a Desktop shortcut. It is a source-build helper, not a system-wide install and it does not edit `PATH`.

启动 / Launch：

```powershell
.\Freefall.cmd                                                              # 桌面应用（无控制台） / desktop app
powershell -ExecutionPolicy Bypass -File .\scripts\start-freefall.ps1 -Console  # 桌面应用（带控制台日志） / with logs
.\.venv\Scripts\freefall-app.exe                                            # 控制台入口 / console entry point
```

首次运行会显示引导与数据披露；可在其中选择**离线 Demo（无需 Key）**。桌面端的 Demo 默认使用 `fake:demo` provider 和 `local` decider，不访问模型网络。 / The first run shows onboarding and the data disclosure, where you can pick the offline Demo. The desktop Demo defaults to provider `fake:demo` and decider `local`, with no model network requests.

不想打开界面时 / Without the GUI：

```powershell
.\.venv\Scripts\python.exe -m freefall.cli run --provider fake:demo --decider local --text "show me a dry run"
```

这是离线演练（Dry-run）：只规划、不点击也不输入。 / This is an offline Dry-run: it plans and narrates, and injects nothing.

## 模式 / Modes

| 模式 / Mode | 行为 / Behavior |
|---|---|
| **Dry-run**（默认 / default） | 只规划与解说，不注入任何输入。 / Plans and narrates; never injects input. |
| **Guide** | 在透明点击穿透覆盖层上画框、箭头、步骤徽章与答疑卡片；永不操作。 / Draws boxes, arrows, step markers and answer cards on a click-through overlay; never acts. |
| **Background** | 绑定单个应用，通过 UI Automation 操作，指针不移动。 / Acts inside one bound app through UI Automation; the pointer stays put. |
| **Drive** | 经桌面应用明确同意后用 `SendInput` 进行真实键鼠操作。 / Real mouse and keyboard input via `SendInput` after explicit consent in the desktop app. |

- 无头原生客户端只在调用方显式给出同意标记时才允许 Drive，它本身没有同意对话框；日常请从桌面应用使用 Drive。 / The headless native client only enables Drive when the caller supplies the explicit consent flag the desktop app passes after its dialog; it has no consent dialog of its own.
- **Private 单应用采集**：默认采集全屏；Private 模式按 PID 和进程启动时间绑定到所选应用的最顶层窗口，窗口隐藏或退出时不发送画面。密码输入框的内容不会通过 UI Automation 被读取、列出或绘制，但**画面像素不会被涂黑**；屏幕上可见的密码仍可能被截入画面。请关闭敏感窗口或使用 Private。 / Full screen is captured by default; Private binds capture to the topmost instance of the selected app by PID and process start time and fails closed when that window is hidden or gone. Password fields are never read, listed, or drawn over through UI Automation, but **frame pixels are not redacted**: a password visible on screen can still be captured. Close sensitive windows or use Private.
- **急停 / Killswitch**：一秒内连按两次 `Esc` 停止任务并释放按住的键。当焦点在管理员（提权）窗口上时，非提权的 Freefall 可能收不到 `Esc×2`（Windows UIPI）；请先点击普通窗口，或从桌面应用停止。 / Press `Esc` twice within one second to stop a run and release held keys. When an elevated (administrator) window has focus, a non-elevated Freefall may not receive `Esc×2` (Windows UIPI); click a normal window first or stop it from the desktop app.

## 模型与密钥 / Models and keys

支持的 provider 包括 OpenAI、Anthropic、Google Gemini、OpenRouter、DeepSeek、Vercel AI Gateway、OpenAI-compatible 端点，以及本地 Ollama / LM Studio。桌面端设置中可选择预设或自定义 `vendor:model`、设置 decider，并保存 API Key。 / Supported providers include OpenAI, Anthropic, Google Gemini, OpenRouter, DeepSeek, Vercel AI Gateway, OpenAI-compatible endpoints, and local Ollama/LM Studio. Desktop Settings lets you pick a preset or custom `vendor:model`, set a decider, and save API keys.

- **桌面应用 / Desktop app**：API Key 用当前 Windows 用户的 DPAPI 加密后保存在 `%LOCALAPPDATA%\Freefall\keys.dpapi`，磁盘上没有明文；明文只传给本地 `freefall serve` 子进程的环境。 / Keys are encrypted for the current Windows user with DPAPI at `%LOCALAPPDATA%\Freefall\keys.dpapi`, never in plaintext on disk; plaintext is passed only to the local `freefall serve` child process environment.
- **CLI**：Key 在调用时从环境变量读取；CLI **不会自动读取 `.env`**。请在你的 shell 或 secret manager 中设置变量；[.env.example](.env.example) 只列出变量名。 / Keys are read from environment variables at call time; the CLI **does not load `.env` automatically**. Export variables in your shell or a secret manager; [.env.example](.env.example) is a reference. On PowerShell, for example: `$env:OPENAI_API_KEY = "..."`.
- 隐私取决于 provider 和 decider 两者：本地模型配远程 decider 仍会把内容发给 decider。CLI 自带的 provider/decider 默认值是远程的；本地使用请显式传入 `--provider` 与 `--decider`。 / Privacy depends on both the provider and the decider: a local model with a remote decider still sends content to that decider. The CLI's built-in provider and decider defaults are remote; pass `--provider` and `--decider` explicitly for local use.

## 隐私与安全 / Privacy and security

- 使用远程 provider 时，模型/决策方可收到：屏幕画面（默认全屏或 Private 应用）、读取到的 UI/无障碍文本（密码框值除外）、任务文本、被输入的文本，以及使用语音功能时的音频或转写。画面像素本身不会被脱敏，屏幕上的可见密码也属于画面内容。 / With a remote provider, the providers can receive screen frames (full screen or the Private app), accessibility/UI text the agent reads (password values excluded), task text, typed text, and audio or transcripts when voice is used. Frame pixels are not redacted, so a password visible on screen is part of the image content.
- 本地记录只留在这台电脑上：`freefall run` 在 `runs/` 下写 JSONL（可包含输入文本，不存画面）；桌面端在 `%LOCALAPPDATA%\Freefall\brain.log` 写日志，5 MiB 轮转并脱敏 API Key 值。请把它们当隐私数据。 / Local records stay on the machine: `freefall run` writes JSONL under `runs/` (may include typed text; no frames); the desktop supervisor writes `%LOCALAPPDATA%\Freefall\brain.log`, rotating at 5 MiB with API-key values redacted. Treat both as private.
- 没有遥测。网络请求只发往你配置的端点；运行可选的 `freefall update ...` 命令时才会访问 GitHub。 / No telemetry. Network requests go to the providers you configure; the optional `freefall update ...` commands contact GitHub only when you run them.
- `--exclude-app` 只在 macOS 上受支持，Windows 上请用 Private 模式。 / `--exclude-app` is supported on macOS but not on Windows; use Private capture.
- 完整边界、密钥存储限制和漏洞报告方式见 [SECURITY.md](SECURITY.md)。 / See [SECURITY.md](SECURITY.md) for the full boundary, key-storage limits and vulnerability reporting.

## 命令行 / CLI

```powershell
.\.venv\Scripts\python.exe -m freefall.cli doctor
.\.venv\Scripts\python.exe -m freefall.cli run --provider fake:demo --decider local --text "show me a dry run"

# 原生客户端：先启动 brain（桌面应用会自动启动，或单独运行下一行） / native client: start a brain first
.\.venv\Scripts\python.exe -m freefall.cli serve

.\clients\target\release\freefall-windows.exe --list-windows
.\clients\target\release\freefall-windows.exe --mode dry-run --text "show me a dry run"
.\clients\target\release\freefall-windows.exe --mode background --private notepad
```

原生客户端默认 `ws://127.0.0.1:8765/v1/session`；`--list-windows` 不需要 brain。Python CLI 的 `run --live` 会要求输入 `live` 确认（除非传入 `--yes-live`）。 / The native client defaults to `ws://127.0.0.1:8765/v1/session`; `--list-windows` needs no brain. The Python CLI's `run --live` asks you to type `live` to confirm unless `--yes-live` is passed.

## 架构 / Architecture

```text
PySide6 desktop app (src/freefall/desktop/)
  ├── BrainManager ──► python -m freefall.cli serve (ws://127.0.0.1:8765/v1/session)
  ├── ClientBridge ──► freefall-windows.exe --stdio (JSON lines)
  └── OverlayWindow / KeyStore (DPAPI) / PushToTalkRecorder / GlobalHotkeyFilter

Python brain (src/freefall/): model providers, safety gate, modes, voice, MCP
Rust client (clients/): shared core plus clients/windows/ — Windows.Graphics.Capture,
UI Automation, SendInput, ShellExecuteW launcher, low-level keyboard/mouse hooks
```

## 开发与测试 / Development and testing

```powershell
# 测试工具与桌面/语音依赖（安装脚本默认只装 .[voice,desktop]） / test tools + desktop/voice extras
.\.venv\Scripts\python.exe -m pip install -e ".[dev,voice,desktop]"
$env:QT_QPA_PLATFORM = "offscreen"

.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider tests/test_docs.py

$env:FREEFALL_PYTHON = "$PWD\.venv\Scripts\python.exe"
cargo test --manifest-path clients\Cargo.toml --locked --workspace

$env:FREEFALL_WINDOWS_E2E = "1"
cargo test --manifest-path clients\Cargo.toml --locked -p freefall-windows --test e2e_windows
```

规则与合并门禁见 [CONTRIBUTING.md](CONTRIBUTING.md)。 / Contributor rules and the merge gate are in [CONTRIBUTING.md](CONTRIBUTING.md).

## 文档 / Documentation

文档站：<https://felixjiashengfu.github.io/freefall-windows/>，由本仓库 `main` 分支的 `docs/` 目录通过 GitHub Pages 发布。站点源文件入口为 [docs/index.html](docs/index.html)。

The documentation site is published from `main` / `docs` on GitHub Pages at <https://felixjiashengfu.github.io/freefall-windows/>. The source entry point is [docs/index.html](docs/index.html).

本地预览（站内本地链接均为相对路径，可在 `docs/` 根目录直接预览） / Local preview (local links are relative, so serving `docs/` at its root works):

```powershell
.\.venv\Scripts\python.exe -m http.server 8000 --directory docs
# 然后打开 http://localhost:8000/
```

`docs/` 的 canonical、`og:url`、`og:image`、`sitemap.xml` 和 `robots.txt` 都指向 `https://felixjiashengfu.github.io/freefall-windows/`；`tests/test_docs.py` 检查站内链接、canonical/OG/JSON-LD、sitemap、robots，并防止旧上游链接与旧营销断言回流。 / The site metadata (canonical, Open Graph, JSON-LD, sitemap and robots) is tied to the same origin, and `tests/test_docs.py` checks internal links plus that metadata and guards against removed upstream content and stale marketing claims.

## 许可证 / License

MIT，见 [LICENSE](LICENSE)。本项目基于 [Freefall](https://github.com/walidboulanouar/freefall)（MIT）适配 Windows，保留上游署名。与 OpenAI、Anthropic、Google 无隶属关系。 / MIT; see [LICENSE](LICENSE). Freefall for Windows is adapted from the MIT-licensed [Freefall](https://github.com/walidboulanouar/freefall) project and retains its attribution. Not affiliated with OpenAI, Anthropic or Google.
