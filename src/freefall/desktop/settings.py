"""Non-secret persistent settings for Freefall Windows desktop app."""

from __future__ import annotations

import json
import locale
import logging
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .secrets import app_data_dir

log = logging.getLogger(__name__)

VALID_HOTKEYS = ("Ctrl+Alt+Space", "Alt+Space", "F9", "Ctrl+Shift+Space")
DEFAULT_STT = "openai:gpt-4o-mini-transcribe"
# Demo and local planners need no cloud key. When the STT setting is still the
# untouched cloud default, the brain uses scripted STT so voice does not fail
# asking for an OpenAI key.
SCRIPTED_VOICE_VENDORS = frozenset({"fake", "ollama", "lmstudio"})

PROVIDER_PRESETS: list[tuple[str, str]] = [
    ("fake:demo", "Demo (离线演示 / No API Key)"),
    ("openrouter:google/gemini-3.1-flash-lite", "OpenRouter · Gemini 3.1 Flash Lite"),
    ("openrouter:anthropic/claude-sonnet-4.6", "OpenRouter · Claude Sonnet 4.6"),
    ("openai:gpt-5.4", "OpenAI · GPT-5.4"),
    ("anthropic:claude-sonnet-4-6", "Anthropic · Claude Sonnet 4.6"),
    ("gemini:gemini-3.1-flash-lite", "Google Gemini · 3.1 Flash Lite"),
    ("deepseek:deepseek-flash", "DeepSeek · Flash (Vision)"),
    ("ollama:qwen2.5vl:7b", "Ollama Local · Qwen2.5-VL 7B"),
    ("lmstudio:local-model", "LM Studio Local"),
]


def is_valid_http_url(url: str) -> bool:
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def effective_stt(provider: str, stt: str) -> str:
    """The STT spec the brain should use for the chosen provider.

    A local or demo planner with the default OpenAI transcription would make
    push-to-talk fail with "no API key for STT openai". Replace that default
    with scripted STT; an STT the user explicitly chose is always kept.
    """
    vendor = (provider or "").partition(":")[0].strip().lower()
    if (stt or "").strip() == DEFAULT_STT and vendor in SCRIPTED_VOICE_VENDORS:
        return "fake:"
    return stt


def default_language() -> str:
    loc = (locale.getlocale()[0] or "").lower()
    return "zh" if "zh" in loc or "chinese" in loc else "en"


def default_settings_path() -> Path:
    return app_data_dir() / "settings.json"


@dataclass
class DesktopSettings:
    language: str = "zh"
    provider: str = "fake:demo"
    decider: str = "local"
    stt: str = DEFAULT_STT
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
        for field_name, default_val in asdict(defaults).items():
            if field_name not in raw:
                continue
            val = raw[field_name]
            if field_name == "port":
                if isinstance(val, bool):
                    continue
                try:
                    val = max(1024, min(65535, int(val)))
                except (TypeError, ValueError):
                    continue
            elif isinstance(default_val, bool):
                if not isinstance(val, bool):
                    continue
            elif isinstance(default_val, str):
                if not isinstance(val, str):
                    continue
                val = val.strip()
                if field_name == "language" and val not in ("zh", "en"):
                    continue
                if field_name == "hotkey" and val not in VALID_HOTKEYS:
                    continue
                if field_name in ("ollama_base_url", "lmstudio_base_url") and val and not is_valid_http_url(val):
                    continue
                if field_name in ("provider", "decider", "stt") and not val:
                    continue
            setattr(defaults, field_name, val)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        log.warning("Failed to load desktop settings from %s: %s", p.name, exc)
        return defaults
    return defaults


def save_settings(settings: DesktopSettings, path: Path | None = None) -> None:
    p = path or default_settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(asdict(settings), ensure_ascii=False, indent=2).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(dir=p.parent, prefix=".settings.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, p)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError as cleanup_exc:
            log.debug("Failed removing temp settings file: %s", cleanup_exc)
        raise
