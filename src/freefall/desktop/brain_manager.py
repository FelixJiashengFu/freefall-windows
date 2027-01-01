"""Local `freefall serve` subprocess supervisor with redacted logging and clean teardown."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading

from PySide6 import QtCore

from ..redact import redact
from .secrets import KeyStore, app_data_dir
from .settings import DesktopSettings, effective_stt

log = logging.getLogger(__name__)
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
MAX_LOG_BYTES = 5 * 1024 * 1024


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
        self._generation = 0
        self._log_path = app_data_dir() / "brain.log"

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def start(self, settings: DesktopSettings) -> None:
        self.stop()
        with self._lock:
            self._stopping = False
            self._ready_emitted = False
            self._generation += 1
            generation = self._generation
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
            stt = effective_stt(settings.provider, settings.stt)
            if stt and stt != "auto":
                cmd.extend(["--stt", stt])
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
                args=(proc, ws_url, generation),
                name="freefall-brain-log",
                daemon=True,
            )
            self._reader.start()

    def _open_log_file(self):
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            if self._log_path.is_file() and self._log_path.stat().st_size >= MAX_LOG_BYTES:
                backup = self._log_path.with_suffix(".log.1")
                os.replace(self._log_path, backup)
            return self._log_path.open("a", encoding="utf-8", errors="replace")
        except OSError as exc:
            log.debug("Could not open brain.log: %s", exc)
            return None

    def _watch_output(self, proc: subprocess.Popen[bytes], ws_url: str, generation: int | None = None) -> None:
        assert proc.stdout is not None
        log_fh = self._open_log_file()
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
                with self._lock:
                    current = generation is None or generation == self._generation
                    emit_ready = current and not self._ready_emitted and "brain listening on ws://" in line
                    if emit_ready:
                        self._ready_emitted = True
                if emit_ready:
                    self.ready.emit(ws_url)
        finally:
            if log_fh is not None:
                log_fh.close()
            try:
                proc.stdout.close()
            except (OSError, ValueError) as exc:
                log.debug("Failed closing brain stdout: %s", exc)
        code = proc.wait()
        with self._lock:
            # A reader from an older generation (a deliberate restart) or a
            # requested stop must not report the exit as a failure.
            stopping = self._stopping or (generation is not None and generation != self._generation)
            ready_emitted = self._ready_emitted
        if stopping:
            return
        if ready_emitted:
            detail = f"brain exited with code {code} after it was ready"
            if last_err:
                detail = f"{detail}: {last_err}"
        else:
            detail = last_err or f"brain exited with code {code}"
        self.failed.emit(detail)
        self.stopped.emit(code)

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except (OSError, ValueError) as exc:
            log.debug("Failed closing brain stdin: %s", exc)
        try:
            proc.wait(timeout=2.5)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except (OSError, subprocess.SubprocessError) as term_exc:
                log.debug("Brain terminate failed, escalating to kill: %s", term_exc)
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except (OSError, subprocess.SubprocessError) as kill_exc:
                    log.debug("Brain kill wait failed: %s", kill_exc)
