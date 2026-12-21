"""Encrypted API key store backed by Windows DPAPI (`crypt32.dll`).

Keys are encrypted for the current Windows user (`CryptProtectData` with
`CRYPTPROTECT_UI_FORBIDDEN`) and stored in `%LOCALAPPDATA%\\Freefall\\keys.dpapi`.
Plaintext keys are never written to disk or logs; they are passed strictly as
environment variables of the local `freefall serve` child process.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import hashlib
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

VENDOR_ENV: dict[str, str] = {
    "openrouter": "OPENROUTER_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "vercel": "AI_GATEWAY_API_KEY",
    "openai-compatible": "OPENAI_COMPATIBLE_API_KEY",
    "deepgram": "DEEPGRAM_API_KEY",
}

CRYPTPROTECT_UI_FORBIDDEN = 0x1


def app_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Local")
    d = Path(base) / "Freefall"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_keystore_path() -> Path:
    return app_data_dir() / "keys.dpapi"


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _make_blob(data: bytes) -> tuple[_DataBlob, ctypes.Array[ctypes.c_ubyte]]:
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data) if data else (ctypes.c_ubyte * 1)()
    blob = _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    return blob, buf


def dpapi_protect(plaintext: bytes) -> bytes:
    """Encrypt bytes using the current Windows user's DPAPI credentials."""
    if sys.platform != "win32":
        raise RuntimeError("DPAPI encryption is only available on Windows")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_blob, _buf = _make_blob(plaintext)
    out_blob = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "Freefall API Keys",
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def dpapi_unprotect(ciphertext: bytes) -> bytes:
    """Decrypt bytes previously protected by `dpapi_protect`."""
    if sys.platform != "win32":
        raise RuntimeError("DPAPI decryption is only available on Windows")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_blob, _buf = _make_blob(ciphertext)
    out_blob = _DataBlob()
    descr = wintypes.LPWSTR()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        ctypes.byref(descr),
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)
        if descr:
            kernel32.LocalFree(descr)


class KeyStore:
    """DPAPI-backed store mapping vendor names (`openai`, `openrouter`, ...) to API keys."""

    def __init__(self, path: Path | None = None):
        self.path = path or default_keystore_path()
        self.last_error: str | None = None

    def load_all(self) -> dict[str, str]:
        self.last_error = None
        if not self.path.is_file():
            return {}
        raw = self.path.read_bytes()
        if not raw:
            return {}
        try:
            decrypted = dpapi_unprotect(raw)
            data = json.loads(decrypted.decode("utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and v.strip()}
            self.last_error = "invalid keystore format"
            log.warning("KeyStore file %s did not decode to a dict", self.path.name)
            return {}
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: unable to decrypt keystore"
            log.warning("KeyStore failed to read %s (%s)", self.path.name, type(exc).__name__)
            return {}

    def _backup_corrupt_if_needed(self) -> None:
        if not self.last_error or not self.path.is_file():
            return
        backup = self.path.with_name(self.path.name + ".corrupt")
        try:
            if not backup.exists():
                self.path.replace(backup)
                log.warning("Backed up unreadable keystore to %s", backup.name)
        except OSError as exc:
            log.warning("Could not back up unreadable keystore: %s", exc)

    def save_all(self, keys: dict[str, str]) -> None:
        cleaned = {k: v.strip() for k, v in keys.items() if k in VENDOR_ENV and v and v.strip()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._backup_corrupt_if_needed()
        if not cleaned:
            if self.path.exists():
                self.path.unlink()
            self.last_error = None
            return
        payload = json.dumps(cleaned, ensure_ascii=False).encode("utf-8")
        encrypted = dpapi_protect(payload)
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, prefix=".keys.", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            if sys.platform != "win32":
                os.chmod(tmp, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(encrypted)
            os.replace(tmp, self.path)
            self.last_error = None
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError as cleanup_exc:
                log.debug("Failed removing temp keystore file: %s", cleanup_exc)
            raise

    def fingerprint(self) -> str:
        """Return a non-secret digest of stored keys for change detection."""
        items = sorted(self.load_all().items())
        h = hashlib.sha256()
        for vendor, value in items:
            h.update(vendor.encode("utf-8"))
            h.update(b"\0")
            h.update(value.encode("utf-8"))
            h.update(b"\0")
        return h.hexdigest()

    def get(self, vendor: str) -> str | None:
        return self.load_all().get(vendor)

    def set(self, vendor: str, key: str | None) -> None:
        if vendor not in VENDOR_ENV:
            raise ValueError(f"unknown vendor: {vendor}")
        keys = self.load_all()
        if key and key.strip():
            keys[vendor] = key.strip()
        else:
            keys.pop(vendor, None)
        self.save_all(keys)

    def masked_summary(self) -> dict[str, str]:
        """Return masked hints (e.g. `****1234`) safe for UI display."""
        keys = self.load_all()
        out: dict[str, str] = {}
        for vendor in VENDOR_ENV:
            val = keys.get(vendor, "")
            if not val:
                out[vendor] = ""
            elif len(val) <= 6:
                out[vendor] = "****"
            else:
                out[vendor] = f"****{val[-4:]}"
        return out

    def child_env(self) -> tuple[dict[str, str], list[str]]:
        """Return `(env_updates, supplied_env_names)` for launching `freefall serve`."""
        keys = self.load_all()
        env_updates: dict[str, str] = {}
        supplied: list[str] = []
        for vendor, env_name in VENDOR_ENV.items():
            val = keys.get(vendor)
            if val:
                env_updates[env_name] = val
                supplied.append(env_name)
        return env_updates, supplied
