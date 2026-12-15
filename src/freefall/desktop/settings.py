"""Non-secret persistent settings for Freefall Windows desktop app."""

from __future__ import annotations

import json
import locale
from dataclasses import asdict, dataclass
from pathlib import Path

from .secrets import app_data_dir

VALID_HOTKEYS = ("Ctrl+Alt+Space", "Alt+Space", "F9", "Ctrl+Shift+Space")

PROVIDER_PRESETS: list[tuple[str, str]] = [
    ("fake:demo", "Demo (离线演示 / No API Key)"),
    ("openrouter:google/gemini-3.1-flash-lite", "OpenRouter · Gemini 3.1 Flash Lite"),
    ("openrouter:anthropic/claude-sonnet-4.6", "OpenRouter · Claude Sonnet 4.6"),
    ("openai:gpt-5.4", "OpenAI · GPT-5.4"),
    ("anthropic:claude-sonnet-4-6", "Anthropic · Claude Sonnet 4.6"),
    ("gemini:gemini-3.1-flash-lite", "Google Gemini · 3.1 Flash Lite"),
    ("deepseek:deepseek-chat", "DeepSeek · Chat"),
    ("ollama:qwen2.5vl:7b", "Ollama Local · Qwen2.5-VL 7B"),
    ("lmstudio:local-model", "LM Studio Local"),
]


def default_language() -> str:
    loc = (locale.getlocale()[0] or "").lower()
    return "zh" if "zh" in loc or "chinese" in loc else "zh"


def default_settings_path() -> Path:
    return app_data_dir() / "settings.json"


@dataclass
class DesktopSettings:
    language: str = "zh"
    provider: str = "fake:demo"
    decider: str = "local"
    stt: str = "openai:gpt-4o-mini-transcribe"
    stt_language: str = ""
    ollama_base_url: str = "http://127.0.0.1:11434/v1"
    lmstudio_base_url: str = "http://127.0.0.1:1234/v1"
    hotkey: str = "Ctrl+Alt+Space"
    port: int = 8765
    always_on_top: bool = True
    compact: bool = False
    onboarding_done: bool = False
    drive_consented: bool = False

    def brain_ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/v1/session"


def load_settings(path: Path | None = None) -> DesktopSettings:
    p = path or default_settings_path()
    defaults = DesktopSettings(language=default_language())
    if not p.is_file():
        return defaults
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return defaults
        for field_name in asdict(defaults):
            if field_name in raw:
                val = raw[field_name]
                if field_name == "port":
                    try:
                        val = max(1024, min(65535, int(val)))
                    except Exception:
                        continue
                elif field_name == "language" and val not in ("zh", "en"):
                    continue
                elif field_name == "hotkey" and val not in VALID_HOTKEYS:
                    continue
                setattr(defaults, field_name, val)
    except Exception:
        return defaults
    return defaults


def save_settings(settings: DesktopSettings, path: Path | None = None) -> None:
    p = path or default_settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(settings), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
