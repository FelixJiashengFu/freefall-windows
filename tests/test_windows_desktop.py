"""Tests for the Windows desktop companion app, DPAPI keystore, overlay & --stdio bridge."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from freefall.config import Config
from freefall.desktop.secrets import KeyStore
from freefall.desktop.settings import DesktopSettings, load_settings, save_settings
from freefall.providers.fake import FakeProvider
from freefall.server import Hub

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop features")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _client_exe() -> Path:
    root = Path(__file__).resolve().parents[1]
    for profile in ("release", "debug"):
        p = root / "clients" / "target" / profile / "freefall-windows.exe"
        if p.is_file():
            return p
    pytest.skip("freefall-windows.exe not built yet")


# ------------------------------------------------------------------ DPAPI & settings
def test_dpapi_keystore_encrypts_and_builds_child_env(tmp_path):
    store = KeyStore(tmp_path / "keys.dpapi")
    secret = "sk-test-secret-value-998877"
    store.set("openrouter", secret)
    store.set("deepseek", "ds-secret-1234")

    raw = store.path.read_bytes()
    assert secret.encode("utf-8") not in raw, "plaintext key must never appear on disk"
    assert b"ds-secret-1234" not in raw

    loaded = store.load_all()
    assert loaded == {"openrouter": secret, "deepseek": "ds-secret-1234"}
    assert store.masked_summary()["openrouter"] == "****8877"

    env_updates, supplied = store.child_env()
    assert env_updates["OPENROUTER_API_KEY"] == secret
    assert env_updates["DEEPSEEK_API_KEY"] == "ds-secret-1234"
    assert set(supplied) == {"OPENROUTER_API_KEY", "DEEPSEEK_API_KEY"}

    store.set("openrouter", None)
    assert store.get("openrouter") is None
    store.set("deepseek", "")
    assert not store.path.exists()


def test_settings_round_trip_and_defaults(tmp_path):
    p = tmp_path / "settings.json"
    s = load_settings(p)
    assert s.provider == "fake:demo"
    assert s.hotkey == "Ctrl+Alt+Space"

    s.language = "en"
    s.provider = "openrouter:google/gemini-3.1-flash-lite"
    s.port = 8799
    s.drive_consented = True
    save_settings(s, p)

    reloaded = load_settings(p)
    assert reloaded.language == "en"
    assert reloaded.provider == "openrouter:google/gemini-3.1-flash-lite"
    assert reloaded.port == 8799
    assert reloaded.drive_consented is True


# ------------------------------------------------------------------ --stdio bridge E2E
def test_rust_stdio_bridge_dry_run_guide_draw_and_confirm(monkeypatch):
    from websockets.asyncio.server import serve

    port = _free_port()
    script = [
        'answer "Click the button"\nbox 100 100 80 30 "Start" @b1 keep\nclick 10 10\ndone "explained"\n',
    ]
    planner = FakeProvider(script=script)
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    stop_ev = None
    loop_holder: list[asyncio.AbstractEventLoop] = []
    ready = threading.Event()

    def run_brain():
        async def main_srv():
            nonlocal stop_ev
            stop_ev = asyncio.Event()
            hub = Hub(Config(provider="fake", decider="fake", stt="fake:search"))
            async with serve(hub.websocket, "127.0.0.1", port, origins=None):
                ready.set()
                await stop_ev.wait()

        loop = asyncio.new_event_loop()
        loop_holder.append(loop)
        asyncio.set_event_loop(loop)
        loop.run_until_complete(main_srv())

    t = threading.Thread(target=run_brain, daemon=True)
    t.start()
    assert ready.wait(5)

    exe = _client_exe()
    proc = subprocess.Popen(
        [str(exe), "--stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    events: list[dict] = []
    try:
        assert proc.stdin is not None and proc.stdout is not None
        first = json.loads(proc.stdout.readline())
        assert first["event"] == "ready"

        proc.stdin.write(
            json.dumps(
                {
                    "cmd": "start",
                    "brain": f"ws://127.0.0.1:{port}/v1/session",
                    "mode": "guide",
                    "enable_draw": True,
                    "fake": True,
                }
            )
            + "\n"
        )
        proc.stdin.flush()

        deadline = time.monotonic() + 10.0
        session_ok = False
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            ev = json.loads(line)
            events.append(ev)
            if ev.get("event") == "session_created":
                session_ok = True
                break
        assert session_ok, events

        proc.stdin.write(json.dumps({"cmd": "send_text", "text": "show me"}) + "\n")
        proc.stdin.flush()

        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            ev = json.loads(line)
            events.append(ev)
            if ev.get("event") == "task_updated" and ev.get("state") == "done":
                break

        draws = [e["draw"] for e in events if e.get("event") == "overlay_draw"]
        assert any(d.get("verb") == "answer" for d in draws), events
        assert any(d.get("verb") == "box" and d.get("id") == "b1" for d in draws), events

        proc.stdin.write(json.dumps({"cmd": "clear_drawings"}) + "\n")
        proc.stdin.write(json.dumps({"cmd": "stop"}) + "\n")
        proc.stdin.flush()
        proc.wait(timeout=5)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)
        if loop_holder and stop_ev is not None:
            loop_holder[0].call_soon_threadsafe(stop_ev.set)
        t.join(timeout=3)


# ------------------------------------------------------------------ Headless Qt UI
def test_headless_pyside6_overlay_confirm_and_controller_smoke(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets

    from freefall.desktop.app import DesktopController
    from freefall.desktop.overlay import OverlayWindow
    from freefall.desktop.ui import ConfirmDialog, MainWindow

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["pytest"])

    # 1. OverlayWindow draw / render / replace / erase / clear
    ov = OverlayWindow()
    ov.add_draw({"verb": "box", "x": 10, "y": 10, "w": 100, "h": 40, "id": "b1", "keep": True})
    ov.add_draw({"verb": "circle", "x": 200, "y": 200, "r": 30, "color": "blue"})
    ov.add_draw({"verb": "arrow", "x1": 10, "y1": 10, "x2": 100, "y2": 100, "straight": True})
    ov.add_draw({"verb": "step", "step": 1, "x": 50, "y": 50, "text": "Click"})
    ov.add_draw({"verb": "answer", "text": "Hello"})
    pix = ov.grab()
    assert not pix.isNull()
    assert ov.item_count == 5
    ov.add_draw({"verb": "box", "x": 20, "y": 20, "w": 80, "h": 30, "id": "b1", "keep": True})
    assert ov.item_count == 5  # @b1 replaced
    ov.add_draw({"verb": "erase", "id": "b1"})
    assert ov.item_count == 4
    ov.clear()
    assert ov.item_count == 0
    ov.close()

    # 2. ConfirmDialog approve / reject
    dlg = ConfirmDialog("en", "press return", 5.0)
    QtCore.QTimer.singleShot(30, dlg.accept)
    assert dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted

    # 3. MainWindow Drive Consent gate (reject keeps dry-run)
    settings = DesktopSettings(
        language="en", provider="fake:demo", decider="local", port=_free_port(), onboarding_done=True
    )
    win = MainWindow(settings)
    monkeypatch.setattr(
        "freefall.desktop.ui.DriveConsentDialog.exec", lambda self: QtWidgets.QDialog.DialogCode.Rejected
    )
    win._on_mode_clicked("drive")
    assert win.current_mode() == "dry-run"
    assert settings.drive_consented is False
    win.prepare_quit()
    win.close()

    # 4. Full DesktopController E2E against real `freefall serve --provider fake:demo` + `freefall-windows --stdio --fake`
    _client_exe()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    ks = KeyStore(tmp_path / "keys.dpapi")
    ctrl = DesktopController(app, settings=settings, keystore=ks, fake_client=True, skip_onboarding=True)

    done = {"ok": False}

    def check_task(ev: dict):
        if ev.get("state") == "done":
            done["ok"] = True

    ctrl.client.task_updated.connect(check_task)
    ctrl.client.session_created.connect(lambda _ev: ctrl.client.send_text("show me a dry run"))

    QtCore.QTimer.singleShot(12000, ctrl.shutdown)
    poll = QtCore.QTimer()
    poll.setInterval(100)
    poll.timeout.connect(lambda: ctrl.shutdown() if done["ok"] else None)
    poll.start()
    app.exec()
    poll.stop()
    ctrl.shutdown()

    assert done["ok"] is True, "DesktopController did not complete fake:demo task"
    assert not ctrl.brain.is_running()
    assert not ctrl.client.is_running()


def test_client_bridge_send_and_stop_are_safe_on_closed_pipe():
    import io

    pytest.importorskip("PySide6")
    from freefall.desktop.client_bridge import ClientBridge

    class _FakeProc:
        def __init__(self):
            self.stdin = io.StringIO()
            self.waited = False

        def poll(self):
            return None

        def wait(self, timeout=None):
            self.waited = True
            return 0

    bridge = ClientBridge()
    old_proc = _FakeProc()
    new_proc = _FakeProc()

    # 1. Closed stdin returns False instead of raising ValueError.
    bridge._proc = old_proc
    old_proc.stdin.close()
    assert bridge._send({"cmd": "start"}) is False

    # 2. Stale expected_proc returns False without writing to the replacement process.
    bridge._proc = new_proc
    assert bridge._send({"cmd": "start"}, expected_proc=old_proc) is False
    assert new_proc.stdin.getvalue() == ""

    # 3. stop_session writes stop, closes stdin cleanly, and clears _proc; repeat calls are safe.
    assert bridge._send({"cmd": "send_text", "text": "hi"}, expected_proc=new_proc) is True
    bridge.stop_session()
    assert bridge._proc is None
    assert bridge._stopping is True
    assert new_proc.waited is True
    assert new_proc.stdin.closed is True
    assert bridge._send({"cmd": "send_text", "text": "after"}) is False
    bridge.stop_session()
