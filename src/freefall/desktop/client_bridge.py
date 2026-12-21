"""Controller for the native Rust `freefall-windows` binary (`--list-windows` & `--stdio`)."""

from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from PySide6 import QtCore

log = logging.getLogger(__name__)
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def find_client_binary() -> Path | None:
    """Locate `freefall-windows.exe` in repo targets, bundled bin, or PATH."""
    env_override = os.environ.get("FREEFALL_WINDOWS_BIN")
    if env_override:
        p = Path(env_override)
        if p.is_file():
            return p

    exe_name = "freefall-windows.exe" if sys.platform == "win32" else "freefall-windows"
    here = Path(__file__).resolve()
    repo_root = here.parents[3]
    candidates = [
        repo_root / "clients" / "target" / "release" / exe_name,
        repo_root / "clients" / "target" / "debug" / exe_name,
        repo_root / "bin" / exe_name,
        Path(sys.executable).resolve().parent / exe_name,
    ]
    for c in candidates:
        if c.is_file():
            return c
    on_path = shutil.which(exe_name)
    return Path(on_path) if on_path else None


def list_visible_windows(binary: Path | None = None) -> list[dict[str, Any]]:
    """Query `freefall-windows --list-windows` and return visible non-empty windows."""
    exe = binary or find_client_binary()
    if exe is None:
        return []
    try:
        res = subprocess.run(
            [str(exe), "--list-windows"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=CREATE_NO_WINDOW,
        )
        if res.returncode != 0:
            return []
        rows = json.loads(res.stdout or "[]")
        if not isinstance(rows, list):
            return []
        out = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            title = str(r.get("title") or "").strip()
            exe_name = str(r.get("exe") or "").strip()
            rect = r.get("rect") or [0, 0, 0, 0]
            # Filter invisible/minimized helper windows with tiny or off-screen bounds.
            if not title or not exe_name:
                continue
            if len(rect) == 4 and (rect[0] < -20000 or rect[2] <= 20 or rect[3] <= 20):
                continue
            out.append(r)
        return out
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError) as exc:
        log.debug("list_visible_windows failed: %s", exc)
        return []


class ClientBridge(QtCore.QObject):
    """Supervises `freefall-windows --stdio` and streams structured Qt signals."""

    ready = QtCore.Signal()
    session_created = QtCore.Signal(dict)
    disclosure = QtCore.Signal(str)
    label_updated = QtCore.Signal(str)
    said = QtCore.Signal(str)
    command_results = QtCore.Signal(list)
    confirm_requested = QtCore.Signal(dict)
    overlay_draw = QtCore.Signal(dict)
    overlay_clear = QtCore.Signal(str)
    task_updated = QtCore.Signal(dict)
    stopped = QtCore.Signal(str)
    error = QtCore.Signal(str)

    def __init__(self, parent: QtCore.QObject | None = None):
        super().__init__(parent)
        self._proc: subprocess.Popen[str] | None = None
        self._write_lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._stopping = False

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start_session(
        self,
        *,
        brain_url: str,
        mode: str = "dry-run",
        drive_consent: bool = False,
        private: str | None = None,
        enable_draw: bool = True,
        fake: bool = False,
        binary: Path | None = None,
    ) -> bool:
        self.stop_session()
        exe = binary or find_client_binary()
        if exe is None:
            msg = "freefall-windows binary not found; build with cargo build --release -p freefall-windows"
            self.error.emit(msg)
            return False

        self._stopping = False
        self._proc = subprocess.Popen(
            [str(exe), "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=CREATE_NO_WINDOW,
        )
        start_cmd = {
            "cmd": "start",
            "brain": brain_url,
            "mode": mode,
            "drive_consent": drive_consent,
            "private": private,
            "enable_draw": enable_draw,
            "fake": fake,
        }
        proc = self._proc
        self._reader = threading.Thread(
            target=self._read_loop,
            args=(proc, start_cmd),
            name="freefall-client-stdio",
            daemon=True,
        )
        self._reader.start()
        return True

    def _send(self, payload: dict[str, Any], *, expected_proc: subprocess.Popen[str] | None = None) -> bool:
        with self._write_lock:
            proc = self._proc
            if self._stopping or (expected_proc is not None and proc is not expected_proc):
                return False
            if proc is None or proc.poll() is not None or proc.stdin is None or proc.stdin.closed:
                return False
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def send_text(self, text: str) -> bool:
        return self._send({"cmd": "send_text", "text": text})

    def send_audio_pcm(self, pcm_bytes: bytes) -> bool:
        if not pcm_bytes:
            return False
        b64 = base64.b64encode(pcm_bytes).decode("ascii")
        return self._send({"cmd": "send_audio", "pcm_b64": b64})

    def send_confirm_reply(self, confirm_id: str, approved: bool) -> bool:
        return self._send({"cmd": "confirm_reply", "confirm_id": confirm_id, "approved": approved})

    def clear_drawings(self) -> bool:
        return self._send({"cmd": "clear_drawings"})

    def stop_session(self) -> None:
        with self._write_lock:
            self._stopping = True
            proc = self._proc
            self._proc = None
            if proc is None:
                return
            if proc.poll() is None and proc.stdin is not None and not proc.stdin.closed:
                try:
                    proc.stdin.write(json.dumps({"cmd": "stop"}, ensure_ascii=False) + "\n")
                    proc.stdin.flush()
                except (OSError, ValueError) as exc:
                    log.debug("Failed writing stop command to client: %s", exc)
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except (OSError, ValueError) as exc:
                log.debug("Failed closing client stdin: %s", exc)
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except (OSError, subprocess.SubprocessError) as term_exc:
                log.debug("Client terminate failed, escalating to kill: %s", term_exc)
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except (OSError, subprocess.SubprocessError) as kill_exc:
                    log.debug("Client kill wait failed: %s", kill_exc)

    def _is_active_proc(self, proc: subprocess.Popen[str]) -> bool:
        with self._write_lock:
            return not self._stopping and self._proc is proc

    def _read_loop(self, proc: subprocess.Popen[str], start_cmd: dict[str, Any]) -> None:
        assert proc.stdout is not None
        sent_start = False
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    self.error.emit(line)
                    continue
                kind = ev.get("event")
                if kind == "ready":
                    if not self._is_active_proc(proc):
                        continue
                    self.ready.emit()
                    if not sent_start:
                        sent_start = True
                        self._send(start_cmd, expected_proc=proc)
                elif kind == "session_created":
                    self.session_created.emit(ev)
                elif kind == "disclosure":
                    self.disclosure.emit(str(ev.get("text") or ""))
                elif kind == "label":
                    self.label_updated.emit(str(ev.get("label") or ""))
                elif kind == "say":
                    self.said.emit(str(ev.get("text") or ""))
                elif kind == "command_results":
                    self.command_results.emit(list(ev.get("results") or []))
                elif kind == "confirm_request":
                    self.confirm_requested.emit(ev)
                elif kind == "overlay_draw":
                    draw_obj = ev.get("draw")
                    if isinstance(draw_obj, dict):
                        self.overlay_draw.emit(draw_obj)
                elif kind == "overlay_clear":
                    self.overlay_clear.emit(str(ev.get("by") or "user"))
                elif kind == "task_updated":
                    self.task_updated.emit(ev)
                elif kind == "stopped":
                    self.stopped.emit(str(ev.get("reason") or "stopped"))
                elif kind == "error":
                    self.error.emit(str(ev.get("message") or "unknown error"))
        finally:
            try:
                proc.stdout.close()
            except (OSError, ValueError) as exc:
                log.debug("Failed closing client stdout: %s", exc)
            proc.wait()
            if self._is_active_proc(proc):
                reason = "client exited"
                self.stopped.emit(reason)
