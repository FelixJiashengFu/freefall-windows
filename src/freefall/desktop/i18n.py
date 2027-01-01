"""Bilingual (中文 / English) strings for Freefall Windows Desktop."""

from __future__ import annotations

STRINGS: dict[str, dict[str, str]] = {
    "zh": {
        "app_title": "Freefall for Windows",
        "brain_starting": "Brain 启动中…",
        "brain_ready": "Brain 就绪",
        "brain_error": "Brain 异常",
        "session_idle": "待命中",
        "session_connecting": "连接客户端中…",
        "session_active": "会话已连接",
        "session_stopped": "已停止",
        "mode_dry_run": "Dry-run 演练",
        "mode_guide": "Guide 教学",
        "mode_background": "Background 后台",
        "mode_drive": "Drive 接管",
        "mode_desc_dry_run": "仅规划步骤并在时间线展示，不发送任何真实鼠标/键盘操作。",
        "mode_desc_guide": "只回答并在屏幕透明覆盖层画框/箭头/步骤徽章，从不操作电脑。",
        "mode_desc_background": "需绑定目标应用：通过 UI Automation 后台点击/输入，不移动鼠标。",
        "mode_desc_drive": "真实鼠标与键盘接管（SendInput）；移动鼠标/打字接管，双击 Esc 急停。",
        "scope_full": "全屏共享",
        "scope_private": "仅单应用 (Private)",
        "refresh_windows": "刷新窗口",
        "pick_window": "选择目标应用…",
        "no_windows": "未检测到可见窗口",
        "need_private_app": "Background 模式需要先选择目标应用（Private 模式）。",
        "input_placeholder": "输入指令，例如：帮我演示一次 dry run 或 打开记事本…",
        "run_btn": "发送",
        "ptt_hold": "按住说话 ({hotkey})",
        "ptt_recording": "正在录音…松开发送",
        "clear_overlay": "清除标注",
        "stop_btn": "急停 (Esc×2)",
        "settings_btn": "设置",
        "compact_btn": "精简",
        "expand_btn": "展开",
        "pin_btn": "置顶",
        "lang_btn": "EN",
        "tray_show": "显示主窗口",
        "tray_clear": "清除屏幕标注",
        "tray_quit": "退出 Freefall",
        "confirm_title": "高风险操作确认",
        "confirm_approve": "允许执行",
        "confirm_deny": "拒绝",
        "confirm_countdown": "剩余 {sec} 秒自动拒绝",
        "drive_consent_title": "启用 Drive 真实键鼠接管模式？",
        "drive_consent_body": (
            "在 Drive 模式下，Freefall 会通过 Windows SendInput 真实移动鼠标、点击并输入文字。\n\n"
            "• 安全护栏：按住任意修饰键时拒绝注入；你动鼠标或打字会立即打断本批操作。\n"
            "• 紧急停止：连续按两次 Esc（1 秒内）立即停止一切操作并释放所有按住的按键。\n"
            "• Windows 权限提示：若当前焦点位于以管理员身份运行的窗口，低权限全局钩子收不到 Esc 急停，"
            "请先点击普通窗口或关闭终端。\n\n"
            "确认允许 Freefall 在此模式接管键鼠吗？"
        ),
        "drive_consent_accept": "我已了解并允许 Drive 模式",
        "drive_consent_cancel": "保持当前安全模式",
        "onboarding_title": "欢迎使用 Freefall for Windows",
        "onboarding_body": (
            "Freefall 是一款开源语音 + 屏幕 AI 助手（基于 MIT 协议由 walidboulanouar/freefall 适配 Windows 11）。\n\n"
            "隐私与数据流说明：\n"
            "• 默认以 Dry-run 模式启动，不会点击或修改你的应用。\n"
            "• 运行期间会把共享画面（全屏或 Private 单应用窗口）、界面无障碍文本（自动排除密码框）及按住说话的语音，"
            "发送给你选择的模型提供商。\n"
            "• 若选择本地 Ollama / LM Studio 或内置 Demo 模型，则数据不离开本机。\n"
            "• 所有 API Key 均通过 Windows DPAPI 加密保存于本地，仅注入给本地 Brain 子进程。\n"
            "• 任何模式下连按两次 Esc 均可立即急停；按一次 Esc 清除屏幕标注。"
        ),
        "onboarding_demo": "先用离线 Demo 体验（无需 Key）",
        "onboarding_config": "去配置模型与 API Key",
        "run_onboarding": "重新显示欢迎与隐私引导",
        "settings_title": "Freefall 设置",
        "tab_models": "模型与语音",
        "tab_keys": "API 密钥 (DPAPI)",
        "tab_general": "快捷键与系统",
        "tab_doctor": "环境体检 (Doctor)",
        "lbl_provider": "规划模型 (Provider):",
        "lbl_custom_provider": "或自定义 spec:",
        "lbl_decider": "安全判断模型 (Decider):",
        "lbl_stt": "语音识别 (STT):",
        "stt_scripted_hint": (
            "当前为本地/演示 Provider：语音将改用脚本转写（{stt}，不联网、不会真正识别内容）。"
            "要使用真实语音识别，请在 STT 栏填写其他规格。"
        ),
        "lbl_stt_lang": "语音语言:",
        "lbl_ollama": "Ollama URL:",
        "lbl_lmstudio": "LM Studio URL:",
        "lbl_hotkey": "全局推按说话热键:",
        "lbl_port": "本地 Brain 端口:",
        "lbl_top": "窗口始终置顶",
        "keys_hint": "密钥通过 Windows DPAPI 当前用户加密保存，磁盘无明文；留空表示保持不变，勾选清除可删除。",
        "clear_key": "清除",
        "run_doctor": "运行 freefall doctor 检查",
        "doctor_running": "正在运行环境体检…",
        "clear_log": "清空日志",
        "copy_log": "复制日志",
        "log_copied": "已复制时间线到剪贴板。",
        "star_project": "☆ 在 GitHub 上点星",
        "save_apply": "保存并重启 Brain",
        "cancel": "取消",
        "log_ready": "桌面客户端已就绪，输入指令或按住 {hotkey} 说话。",
        "log_overlay_cleared": "已清除屏幕标注。",
        "log_mic_err": "麦克风不可用: {err}",
        "log_hotkey_failed": "全局热键 {hotkey} 注册失败（可能被其他程序占用），可在设置中更换。",
        "log_hotkey_kept": "全局热键 {hotkey} 注册失败（可能被其他程序占用），继续使用 {old}。",
        "log_keys_restarted": "检测到密钥或本地模型地址已更新，正在重启 Brain…",
        "log_keystore_corrupt": "现有 DPAPI 密钥文件无法解密（已备份为 .corrupt，不会直接覆盖）。",
        "invalid_url": "本地模型 URL 必须以 http:// 或 https:// 开头。",
        "session_running": "任务执行中…",
    },
    "en": {
        "app_title": "Freefall for Windows",
        "brain_starting": "Starting Brain…",
        "brain_ready": "Brain Ready",
        "brain_error": "Brain Error",
        "session_idle": "Idle",
        "session_connecting": "Connecting client…",
        "session_active": "Session Active",
        "session_stopped": "Stopped",
        "mode_dry_run": "Dry-run",
        "mode_guide": "Guide",
        "mode_background": "Background",
        "mode_drive": "Drive",
        "mode_desc_dry_run": "Plans every step in the timeline and posts zero real mouse/keyboard input.",
        "mode_desc_guide": "Answers in writing and draws on a click-through screen overlay; never acts.",
        "mode_desc_background": "Binds to one target app and acts via UI Automation without moving your mouse.",
        "mode_desc_drive": "Real mouse/keyboard injection (SendInput); moving mouse interrupts, Esc×2 stops.",
        "scope_full": "Full Screen",
        "scope_private": "Private App",
        "refresh_windows": "Refresh",
        "pick_window": "Select target app…",
        "no_windows": "No visible windows found",
        "need_private_app": "Background mode requires selecting a target app (Private mode).",
        "input_placeholder": "Ask Freefall (e.g. show me a dry run or open Notepad)…",
        "run_btn": "Run",
        "ptt_hold": "Hold to Talk ({hotkey})",
        "ptt_recording": "Recording… release to send",
        "clear_overlay": "Clear Overlay",
        "stop_btn": "STOP (Esc×2)",
        "settings_btn": "Settings",
        "compact_btn": "Compact",
        "expand_btn": "Expand",
        "pin_btn": "On Top",
        "lang_btn": "中文",
        "tray_show": "Show Window",
        "tray_clear": "Clear Overlay",
        "tray_quit": "Quit Freefall",
        "confirm_title": "Action Confirmation",
        "confirm_approve": "Approve",
        "confirm_deny": "Deny",
        "confirm_countdown": "Auto-deny in {sec}s",
        "drive_consent_title": "Enable Drive Mode (Real Input)?",
        "drive_consent_body": (
            "In Drive mode, Freefall sends real mouse clicks and keystrokes via Windows SendInput.\n\n"
            "• Safety guard: refused while a modifier key is held; your mouse/typing interrupts the batch.\n"
            "• Emergency stop: press Esc twice within 1 second to stop everything and release held keys.\n"
            "• Admin-window caveat: if an elevated (Administrator) window has focus, standard hooks cannot "
            "receive Esc×2 — click a normal window or close the host terminal.\n\n"
            "Allow Freefall to operate real mouse and keyboard in Drive mode?"
        ),
        "drive_consent_accept": "I Understand — Enable Drive",
        "drive_consent_cancel": "Keep Safe Mode",
        "onboarding_title": "Welcome to Freefall for Windows",
        "onboarding_body": (
            "Freefall is an open-source voice + screen AI agent (adapted for Windows 10/11 under MIT from "
            "walidboulanouar/freefall).\n\n"
            "Privacy & Safety Disclosure:\n"
            "• Starts in Dry-run mode by default — nothing is clicked or typed.\n"
            "• When running, captured frames (Full Screen or Private target window), accessibility text "
            "(password fields are always excluded), and push-to-talk audio go to your chosen provider.\n"
            "• Choose Demo or local Ollama / LM Studio to keep everything on this PC.\n"
            "• API keys are encrypted per-user with Windows DPAPI and passed only to the local Brain process.\n"
            "• Press Esc twice to emergency-stop anytime; single Esc clears Guide drawings."
        ),
        "onboarding_demo": "Start Offline Demo (No Key)",
        "onboarding_config": "Configure Model & API Key",
        "run_onboarding": "Show Welcome & Privacy Onboarding Again",
        "settings_title": "Freefall Settings",
        "tab_models": "Model & Voice",
        "tab_keys": "API Keys (DPAPI)",
        "tab_general": "Hotkey & System",
        "tab_doctor": "Diagnostics (Doctor)",
        "lbl_provider": "Planner Provider:",
        "lbl_custom_provider": "Or custom spec:",
        "lbl_decider": "Safety Decider:",
        "lbl_stt": "Speech-to-Text (STT):",
        "stt_scripted_hint": (
            "Local/Demo provider selected: voice uses scripted STT ({stt}, no network, no real transcription). "
            "Enter another STT spec for real speech recognition."
        ),
        "lbl_stt_lang": "Spoken Language:",
        "lbl_ollama": "Ollama URL:",
        "lbl_lmstudio": "LM Studio URL:",
        "lbl_hotkey": "Global Push-to-Talk Hotkey:",
        "lbl_port": "Local Brain Port:",
        "lbl_top": "Keep Window Always on Top",
        "keys_hint": "Keys are encrypted with Windows DPAPI (never plaintext on disk). Leave blank to keep existing.",
        "clear_key": "Clear",
        "run_doctor": "Run freefall doctor",
        "doctor_running": "Running diagnostics…",
        "clear_log": "Clear Log",
        "copy_log": "Copy Log",
        "log_copied": "Timeline copied to clipboard.",
        "star_project": "☆ Star on GitHub",
        "save_apply": "Save & Restart Brain",
        "cancel": "Cancel",
        "log_ready": "Desktop companion ready. Type a task or hold {hotkey} to talk.",
        "log_overlay_cleared": "Overlay cleared.",
        "log_mic_err": "Microphone unavailable: {err}",
        "log_hotkey_failed": "Could not register global hotkey {hotkey} (may be in use by another app). Change it in Settings.",
        "log_hotkey_kept": ("Could not register global hotkey {hotkey} (may be in use by another app); keeping {old}."),
        "log_keys_restarted": "API keys or local endpoint changed; restarting Brain…",
        "log_keystore_corrupt": "Existing DPAPI keystore could not be decrypted (backed up as .corrupt before overwrite).",
        "invalid_url": "Local endpoint URL must start with http:// or https://.",
        "session_running": "Task Running…",
    },
}


def tr(lang: str, key: str, **kwargs) -> str:
    table = STRINGS.get(lang, STRINGS["zh"])
    text = table.get(key) or STRINGS["en"].get(key, key)
    return text.format(**kwargs) if kwargs else text
