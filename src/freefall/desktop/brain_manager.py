"""Local `freefall serve` subprocess supervisor with redacted logging and clean teardown."""

from __future__ import annotations

import os
import subprocess
import sys
import threading

from PySide6 import QtCore

from ..redact import redact
from .secrets import KeyStore, app_data_dir
from .settings import DesktopSettings

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class BrainManager(QtCore.QObject):
    ready = QtCore.Signal(str)  # ws://127.0.0.1:<port>/v1/session
    log_line = QtCore.Signal(str)
    failed = QtCore.Signal(str)
    stopped = QtCore.Signal(int)

    def __init__(self, keystore: KeyStore | None = None, parent: QtCore.QObject | None = None):
        super().__init__(parent)
        self._keystore = keystore or KeyStore()
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader: threading.Thread | None = None
        self._lock = threading.Lock()
        self._stopping = False
        self._ready_emitted = False
        self._log_path = app_data_dir() / "brain.log"

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def start(self, settings: DesktopSettings) -> None:
        self.stop()
        with self._lock:
            self._stopping = False
            self._ready_emitted = False
            env = os.environ.copy()
            env["FREEFALL_EXIT_WITH_APP"] = "1"
            env["PYTHONUNBUFFERED"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            key_env, supplied = self._keystore.child_env()
            env.update(key_env)
            env["FREEFALL_APP_KEYS"] = ",".join(supplied)
            if settings.ollama_base_url:
                env["FREEFALL_OLLAMA_BASE_URL"] = settings.ollama_base_url
            if settings.lmstudio_base_url:
                env["FREEFALL_LMSTUDIO_BASE_URL"] = settings.lmstudio_base_url

            cmd = [
                sys.executable,
                "-m",
                "freefall.cli",
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(settings.port),
                "--provider",
                settings.provider,
                "--decider",
                settings.decider,
            ]
            if settings.stt and settings.stt != "auto":
                cmd.extend(["--stt", settings.stt])
            if settings.stt_language:
                cmd.extend(["--stt-language", settings.stt_language])

            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=CREATE_NO_WINDOW,
            )
            ws_url = settings.brain_ws_url()
            proc = self._proc
            self._reader = threading.Thread(
                target=self._watch_output,
                args=(proc, ws_url),
                name="freefall-brain-log",
                daemon=True,
            )
            self._reader.start()

    def _watch_output(self, proc: subprocess.Popen[bytes], ws_url: str) -> None:
        assert proc.stdout is not None
        log_fh = None
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            log_fh = self._log_path.open("a", encoding="utf-8", errors="replace")
        except OSError:
            log_fh = None

        last_err = ""
        try:
            for raw in proc.stdout:
                line = redact(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
                if not line:
                    continue
                if log_fh is not None:
                    log_fh.write(line + "\n")
                    log_fh.flush()
                self.log_line.emit(line)
                if "error:" in line.lower():
                    last_err = line
                if not self._ready_emitted and "brain listening on ws://" in line:
                    self._ready_emitted = True
                    self.ready.emit(ws_url)
        finally:
            if log_fh is not None:
                log_fh.close()
        code = proc.wait()
        if not self._stopping:
            if not self._ready_emitted:
                self.failed.emit(last_err or f"brain exited with code {code}")
            self.stopped.emit(code)

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=2.5)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
