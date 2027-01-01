"""Cross-platform tests for Freefall Windows desktop modules (no Win32 required)."""

from __future__ import annotations

import io
import json
import os
import sys
import types

import pytest

from freefall.desktop import audio, i18n, secrets, settings


def test_i18n_zh_en_key_parity_and_interpolation():
    zh_keys = set(i18n.STRINGS["zh"])
    en_keys = set(i18n.STRINGS["en"])
    assert zh_keys == en_keys, f"missing zh={en_keys - zh_keys}, en={zh_keys - en_keys}"
    assert "Ctrl+Alt+Space" in i18n.tr("zh", "log_ready", hotkey="Ctrl+Alt+Space")
    assert "Ctrl+Alt+Space" in i18n.tr("en", "log_ready", hotkey="Ctrl+Alt+Space")
    assert i18n.tr("fr", "app_title") == i18n.STRINGS["zh"]["app_title"]
    assert i18n.tr("en", "nonexistent_key_xyz") == "nonexistent_key_xyz"


def test_settings_locale_default_validation_and_atomic_save(tmp_path, monkeypatch):
    monkeypatch.setattr(settings.locale, "getlocale", lambda: ("en_US", "UTF-8"))
    assert settings.default_language() == "en"
    monkeypatch.setattr(settings.locale, "getlocale", lambda: ("zh_CN", "UTF-8"))
    assert settings.default_language() == "zh"

    p = tmp_path / "settings.json"
    s = settings.load_settings(p)
    assert s.provider == "fake:demo"
    assert any(spec == "deepseek:deepseek-flash" for spec, _ in settings.PROVIDER_PRESETS)

    assert settings.is_valid_http_url("http://127.0.0.1:11434/v1")
    assert settings.is_valid_http_url("https://example.com/v1")
    assert not settings.is_valid_http_url("file:///etc/passwd")
    assert not settings.is_valid_http_url("javascript:alert(1)")
    assert not settings.is_valid_http_url("")

    # Malformed types must never silently bypass Drive consent or corrupt settings.
    p.write_text(
        json.dumps(
            {
                "language": "de",
                "hotkey": "Win+Z",
                "port": True,
                "drive_consented": "false",
                "always_on_top": "no",
                "ollama_base_url": "file:///bad",
                "lmstudio_base_url": 123,
                "provider": "",
                "stt": "openai:gpt-4o-mini-transcribe",
            }
        ),
        encoding="utf-8",
    )
    loaded = settings.load_settings(p)
    assert loaded.drive_consented is False
    assert loaded.always_on_top is True
    assert loaded.port == 8765
    assert loaded.language == "zh"
    assert loaded.hotkey == "Ctrl+Alt+Space"
    assert loaded.ollama_base_url == "http://127.0.0.1:11434/v1"
    assert loaded.lmstudio_base_url == "http://127.0.0.1:1234/v1"
    assert loaded.provider == "fake:demo"

    # Clamping & corrupt JSON handling.
    p.write_text(json.dumps({"port": 80, "language": "en"}), encoding="utf-8")
    clamped = settings.load_settings(p)
    assert clamped.port == 1024
    assert clamped.language == "en"
    assert clamped.brain_ws_url() == "ws://127.0.0.1:1024/v1/session"

    p.write_text("{not-json", encoding="utf-8")
    assert settings.load_settings(p).provider == "fake:demo"

    # Round-trip atomic save.
    clamped.port = 8799
    clamped.drive_consented = True
    settings.save_settings(clamped, p)
    reloaded = settings.load_settings(p)
    assert reloaded.port == 8799 and reloaded.drive_consented is True
    assert not list(tmp_path.glob(".settings.*.tmp"))


def test_keystore_mocked_dpapi_fingerprint_and_corrupt_backup(tmp_path, monkeypatch):
    # Simple reversible mock so DPAPI semantics can be tested on any OS.
    prefix = b"MOCKDPAPI:"
    monkeypatch.setattr(secrets, "dpapi_protect", lambda data: prefix + data[::-1])

    def fake_unprotect(blob: bytes) -> bytes:
        if not blob.startswith(prefix):
            raise RuntimeError("bad ciphertext")
        return blob[len(prefix) :][::-1]

    monkeypatch.setattr(secrets, "dpapi_unprotect", fake_unprotect)

    p = tmp_path / "keys.dpapi"
    ks = secrets.KeyStore(p)
    assert ks.load_all() == {}
    fp0 = ks.fingerprint()

    ks.set("openrouter", "sk-test-123456")
    assert ks.last_error is None
    assert b"sk-test-123456" not in p.read_bytes()
    assert ks.get("openrouter") == "sk-test-123456"
    assert ks.masked_summary()["openrouter"] == "****3456"
    assert ks.fingerprint() != fp0

    ks.set("deepseek", "short")
    assert ks.masked_summary()["deepseek"] == "****"
    env, supplied = ks.child_env()
    assert env == {"OPENROUTER_API_KEY": "sk-test-123456", "DEEPSEEK_API_KEY": "short"}
    assert set(supplied) == {"OPENROUTER_API_KEY", "DEEPSEEK_API_KEY"}

    with pytest.raises(ValueError, match="unknown vendor"):
        ks.set("unknown_vendor", "x")

    # Clearing all keys removes the file cleanly.
    ks.set("openrouter", None)
    ks.set("deepseek", "  ")
    assert not p.exists()

    # Corrupt file is preserved as .corrupt before overwrite.
    p.write_bytes(b"corrupt-bytes")
    assert ks.load_all() == {}
    assert ks.last_error is not None
    ks.set("openai", "sk-new-9999")
    assert (tmp_path / "keys.dpapi.corrupt").read_bytes() == b"corrupt-bytes"
    assert ks.get("openai") == "sk-new-9999"
    assert ks.last_error is None


def test_keystore_app_data_dir_respects_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    d = secrets.app_data_dir()
    assert d == tmp_path / "Freefall" and d.is_dir()
    assert secrets.default_keystore_path() == d / "keys.dpapi"


def test_push_to_talk_recorder_with_fake_sounddevice(monkeypatch):
    state = {"started": False, "stopped": False, "closed": False}

    class FakeStream:
        def __init__(self, *, samplerate, channels, dtype, blocksize, callback):
            assert samplerate == 24000 and channels == 1 and dtype == "int16" and blocksize == 960
            self.cb = callback

        def start(self):
            state["started"] = True
            self.cb(b"\x01\x00" * 4, 4, None, None)

        def stop(self):
            state["stopped"] = True

        def close(self):
            state["closed"] = True

    fake_sd = types.SimpleNamespace(RawInputStream=FakeStream)
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)

    rec = audio.PushToTalkRecorder()
    assert not rec.is_recording
    rec.start()
    assert rec.is_recording and state["started"]
    rec._stream.cb(b"\x02\x00" * 4, 4, None, None)
    rec.start()  # idempotent
    pcm = rec.stop()
    assert pcm == b"\x01\x00" * 4 + b"\x02\x00" * 4
    assert not rec.is_recording and state["stopped"] and state["closed"]
    assert rec.stop() == b""


def test_desktop_qt_modules_cross_platform(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets

    from freefall.desktop import brain_manager, client_bridge, hotkey, overlay, ui

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["pytest"])

    # Overlay color parsing, NaN/Inf resilience, fade opacity, erase & cap.
    assert overlay.resolve_color("blue").isValid()
    assert overlay.resolve_color("#11223380").alpha() == 0x80
    assert overlay.resolve_color("not-a-color").isValid()
    assert overlay._safe_float("NaN", 7.0) == 7.0
    assert overlay._safe_float(float("inf"), 9.0) == 9.0
    assert overlay._safe_float("bad", 3.0) == 3.0

    ov = overlay.OverlayWindow()
    ov.add_draw({"verb": "box", "x": "bad", "y": float("nan"), "w": 80, "h": 40, "id": "b1", "keep": True})
    ov.add_draw({"verb": "stroke", "points": [[1, 2], ["bad"], [10, 20]], "color": "mint"})
    ov.add_draw({"verb": "marker", "points": [[5, 5], [20, 20]], "color": "yellow"})
    ov.add_draw({"verb": "point", "x": 30, "y": 40, "text": "Here"})
    ov.add_draw({"verb": "label", "x": 50, "y": 60, "text": "Tag"})
    ov.add_draw({"verb": "card", "text": "Card body", "x": 10, "y": 10})
    ov.add_draw({"verb": "answer", "text": "Answer body"})
    assert not ov.grab().isNull()
    assert ov.item_count == 7
    ov.add_draw({"verb": "erase", "id": "b1"})
    assert ov.item_count == 6
    ov.add_draw({"verb": "clear"})
    assert ov.item_count == 0
    ov.close()

    # ClientBridge safety & empty PCM guard.
    class _FakeProc:
        def __init__(self):
            self.stdin = io.StringIO()
            self.waited = False

        def poll(self):
            return None

        def wait(self, timeout=None):
            self.waited = True
            return 0

    br = client_bridge.ClientBridge()
    proc = _FakeProc()
    br._proc = proc
    assert br.send_audio_pcm(b"") is False
    assert br.send_audio_pcm(b"\x00\x01") is True
    assert br.clear_drawings() is True
    assert br.send_confirm_reply("c1", True) is True
    br.stop_session()
    assert proc.waited is True

    # BrainManager log rotation & redaction helper.
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    bm = brain_manager.BrainManager(secrets.KeyStore(tmp_path / "keys.dpapi"))
    bm._log_path = tmp_path / "brain.log"
    bm._log_path.write_bytes(b"x" * (brain_manager.MAX_LOG_BYTES + 10))
    fh = bm._open_log_file()
    assert fh is not None
    fh.close()
    assert (tmp_path / "brain.log.1").is_file()

    # Hotkey filter gracefully no-ops off Windows; on Windows invalid specs fail cleanly.
    hk = hotkey.GlobalHotkeyFilter(lambda: None, lambda: None)
    if sys.platform != "win32":
        assert hk.register("Ctrl+Alt+Space") is False
    else:
        assert hk.register("Win+Z") is False
        assert isinstance(hk.register("Ctrl+Alt+Space"), bool)
    hk.unregister()

    # MainWindow background mode switch emits exactly ONE request_mode_change with mode="background".
    s = settings.DesktopSettings(language="en", provider="fake:demo")
    win = ui.MainWindow(s)
    win.set_windows([{"exe": "notepad.exe", "title": "Untitled"}])
    emitted: list[tuple[str, object]] = []
    win.request_mode_change.connect(lambda m, p: emitted.append((m, p)))
    win._on_mode_clicked("background")
    assert emitted == [("background", "notepad.exe")]
    win.set_session_status("running", "demo")
    win.append_log("hello", "ok")
    win._copy_timeline()
    assert QtWidgets.QApplication.clipboard().text().startswith("hello")
    win.prepare_quit()
    win.close()

    # Keep Qt event queue tidy.
    app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 10)


def test_desktop_dialogs_bridge_brain_and_controller_lifecycle(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import subprocess
    import time

    from PySide6 import QtCore, QtWidgets

    from freefall.desktop import app as desktop_app
    from freefall.desktop import brain_manager, client_bridge, overlay, ui

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["pytest"])

    # --- OverlayWindow remaining verbs, fade opacity, eviction & expiry
    ov = overlay.OverlayWindow()
    ov.add_draw({"verb": "circle", "x": 100, "y": 100, "r": 25, "text": "C"})
    ov.add_draw({"verb": "ellipse", "x": 50, "y": 50, "w": 60, "h": 40, "color": "purple"})
    ov.add_draw({"verb": "line", "x1": 10, "y1": 10, "x2": 100, "y2": 80, "text": "L"})
    ov.add_draw({"verb": "arrow", "x1": 20, "y1": 20, "x2": 120, "y2": 90, "text": "A"})
    ov.add_draw({"verb": "arrow", "x1": 10, "y1": 10, "x2": 60, "y2": 60, "straight": True})
    ov.add_draw({"verb": "step", "step": 2, "x": 80, "y": 80, "text": "Two"})
    assert not ov.grab().isNull()
    now = time.monotonic()
    assert overlay._item_opacity(ov._items[0], now) == 1.0
    ov._items[0].expires_at = now + 0.6
    assert 0.0 < overlay._item_opacity(ov._items[0], now) < 1.0
    ov._items[0].expires_at = now - 1.0
    assert overlay._item_opacity(ov._items[0], now) == 0.0
    ov._expire_items()
    for i in range(overlay.MAX_KEPT_ITEMS + 2):
        ov.add_draw({"verb": "box", "x": i, "y": i, "w": 20, "h": 20, "id": f"k{i}", "keep": True})
    for i in range(overlay.MAX_VISIBLE_ITEMS + 2):
        ov.add_draw({"verb": "label", "x": i, "y": i, "text": f"t{i}"})
    assert ov.item_count == overlay.MAX_VISIBLE_ITEMS
    ov.clear()
    assert ov.item_count == 0
    ov.close()

    # --- list_visible_windows filtering & error handling
    fake_exe = tmp_path / "freefall-windows"
    fake_exe.write_text("", encoding="utf-8")
    payload = [
        {"exe": "notepad.exe", "title": "Notes", "rect": [0, 0, 800, 600]},
        {"exe": "helper.exe", "title": "Offscreen", "rect": [-32000, -32000, 100, 100]},
        {"exe": "tiny.exe", "title": "", "rect": [0, 0, 200, 200]},
        "not-a-dict",
    ]
    monkeypatch.setattr(
        client_bridge.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout=json.dumps(payload), stderr=""),
    )
    rows = client_bridge.list_visible_windows(fake_exe)
    assert len(rows) == 1 and rows[0]["exe"] == "notepad.exe"
    monkeypatch.setattr(
        client_bridge.subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(OSError("boom")),
    )
    assert client_bridge.list_visible_windows(fake_exe) == []
    assert client_bridge.list_visible_windows(None) in ([], rows)

    # --- ClientBridge._read_loop dispatches every event type cleanly
    lines = [
        "\n",
        "not-json-line\n",
        json.dumps({"event": "ready"}) + "\n",
        json.dumps({"event": "session_created", "session": "s1", "provider": "fake:demo"}) + "\n",
        json.dumps({"event": "disclosure", "text": "sharing full screen"}) + "\n",
        json.dumps({"event": "label", "label": "thinking"}) + "\n",
        json.dumps({"event": "say", "text": "hi"}) + "\n",
        json.dumps({"event": "command_results", "results": [{"ok": True, "observed": {"via": "uia"}}]}) + "\n",
        json.dumps({"event": "confirm_request", "confirm_id": "c1", "summary": "delete?", "countdown_s": 5}) + "\n",
        json.dumps({"event": "overlay_draw", "draw": {"verb": "box", "x": 1, "y": 2, "w": 3, "h": 4}}) + "\n",
        json.dumps({"event": "overlay_clear", "by": "user"}) + "\n",
        json.dumps({"event": "task_updated", "state": "done", "title": "t1"}) + "\n",
        json.dumps({"event": "stopped", "reason": "done"}) + "\n",
        json.dumps({"event": "error", "message": "oops"}) + "\n",
    ]

    class _ReadProc:
        def __init__(self):
            self.stdin = io.StringIO()
            self.stdout = io.StringIO("".join(lines))

        def poll(self):
            return None

        def wait(self, timeout=None):
            return 0

    br = client_bridge.ClientBridge()
    rp = _ReadProc()
    br._proc = rp
    seen: dict[str, list] = {
        k: []
        for k in (
            "ready",
            "session",
            "disclosure",
            "label",
            "say",
            "results",
            "confirm",
            "draw",
            "clear",
            "task",
            "stopped",
            "error",
        )
    }
    br.ready.connect(lambda: seen["ready"].append(1))
    br.session_created.connect(seen["session"].append)
    br.disclosure.connect(seen["disclosure"].append)
    br.label_updated.connect(seen["label"].append)
    br.said.connect(seen["say"].append)
    br.command_results.connect(seen["results"].append)
    br.confirm_requested.connect(seen["confirm"].append)
    br.overlay_draw.connect(seen["draw"].append)
    br.overlay_clear.connect(seen["clear"].append)
    br.task_updated.connect(seen["task"].append)
    br.stopped.connect(seen["stopped"].append)
    br.error.connect(seen["error"].append)
    br._read_loop(rp, {"cmd": "start", "brain": "ws://127.0.0.1:8765/v1/session"})
    assert len(seen["ready"]) == 1 and '"cmd": "start"' in rp.stdin.getvalue()
    assert seen["disclosure"] == ["sharing full screen"]
    assert seen["say"] == ["hi"]
    assert len(seen["draw"]) == 1 and seen["clear"] == ["user"]
    assert len(seen["error"]) == 2  # raw non-json line + error event
    assert seen["stopped"] == ["done", "client exited"]

    # --- BrainManager._watch_output redacts secrets, emits ready & failure
    bm = brain_manager.BrainManager(secrets.KeyStore(tmp_path / "keys.dpapi"))
    bm._log_path = tmp_path / "brain_watch.log"

    class _BrainProc:
        def __init__(self, data: bytes, code: int = 0):
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO(data)
            self._code = code

        def wait(self, timeout=None):
            return self._code

    ready_urls: list[str] = []
    fails: list[str] = []
    bm.ready.connect(ready_urls.append)
    bm.failed.connect(fails.append)
    bm._watch_output(
        _BrainProc(b"sk-1234567890abcdef1234567890\nbrain listening on ws://127.0.0.1:8765/v1/session\n"),
        "ws://127.0.0.1:8765/v1/session",
    )
    assert ready_urls == ["ws://127.0.0.1:8765/v1/session"]
    assert "sk-1234567890abcdef1234567890" not in bm._log_path.read_text(encoding="utf-8")
    assert len(fails) == 1 and "after it was ready" in fails[0]
    fails.clear()
    bm._ready_emitted = False
    bm._watch_output(_BrainProc(b"error: bad config\n", code=2), "ws://127.0.0.1:8765/v1/session")
    assert fails == ["error: bad config"]
    bm._proc = _BrainProc(b"")
    bm.stop()
    assert bm._proc is None

    # --- Dialogs: Onboarding, DriveConsent, ConfirmDialog auto-deny, SettingsDialog async doctor + save
    onb = ui.OnboardingDialog("en")
    onb._go_settings()
    assert onb.open_settings is True

    drv = ui.DriveConsentDialog("en")
    drv.close()

    cd = ui.ConfirmDialog("en", "delete file", 1.0)
    cd._on_tick()
    assert cd.result() == QtWidgets.QDialog.DialogCode.Rejected

    monkeypatch.setattr(secrets, "dpapi_protect", lambda data: b"MOCK:" + data)
    monkeypatch.setattr(secrets, "dpapi_unprotect", lambda blob: blob[5:])
    ks = secrets.KeyStore(tmp_path / "dlg_keys.dpapi")
    s = settings.DesktopSettings(language="en", provider="fake:demo")
    sdlg = ui.SettingsDialog(s, ks)
    monkeypatch.setattr(
        ui.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout="doctor ok", stderr=""),
    )
    sdlg._run_doctor()
    for _ in range(50):
        qapp.processEvents()
        if not sdlg._doctor_running:
            break
        time.sleep(0.02)
    assert "doctor ok" in sdlg._doc_out.toPlainText()
    sdlg._ollama_url.setText("file:///invalid")
    monkeypatch.setattr(ui.QtWidgets.QMessageBox, "warning", lambda *a, **kw: None)
    sdlg._save()
    assert sdlg.result() != QtWidgets.QDialog.DialogCode.Accepted
    sdlg._ollama_url.setText("http://127.0.0.1:11434/v1")
    sdlg._provider_custom.setText("openai:gpt-5.4")
    sdlg._key_inputs["openai"][0].setText("sk-live-test-4242")
    sdlg._save()
    assert s.provider == "openai:gpt-5.4"
    assert ks.get("openai") == "sk-live-test-4242"

    # --- DesktopController full signal choreography (no real subprocesses)
    monkeypatch.setattr(desktop_app, "save_settings", lambda *a, **kw: None)
    monkeypatch.setattr(desktop_app.BrainManager, "start", lambda self, _s: None)
    monkeypatch.setattr(desktop_app.BrainManager, "stop", lambda self: None)
    started_calls: list[dict] = []
    sent_texts: list[str] = []
    sent_audio: list[bytes] = []
    sent_confirms: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        desktop_app.ClientBridge,
        "start_session",
        lambda self, **kw: (started_calls.append(kw), True)[1],
    )
    monkeypatch.setattr(desktop_app.ClientBridge, "stop_session", lambda self: None)
    monkeypatch.setattr(desktop_app.ClientBridge, "send_text", lambda self, t: (sent_texts.append(t), True)[1])
    monkeypatch.setattr(desktop_app.ClientBridge, "send_audio_pcm", lambda self, b: (sent_audio.append(b), True)[1])
    monkeypatch.setattr(
        desktop_app.ClientBridge, "send_confirm_reply", lambda self, cid, ok: (sent_confirms.append((cid, ok)), True)[1]
    )
    monkeypatch.setattr(desktop_app.ClientBridge, "clear_drawings", lambda self: True)

    ctrl = desktop_app.DesktopController(qapp, settings=s, keystore=ks, fake_client=True, skip_onboarding=True)
    ctrl.client.disclosure.emit("Privacy disclosure text")
    ctrl._on_brain_ready("ws://127.0.0.1:8765/v1/session")
    assert len(started_calls) == 1

    # Queue text & audio while client is not running, then flush on session_created.
    ctrl._run_text("hello")
    ctrl.recorder._recording = True
    monkeypatch.setattr(ctrl.recorder, "stop", lambda: b"\x01\x02")
    ctrl._on_ptt_stop()
    ctrl._on_session_created({"session": "s99", "provider": "fake:demo"})
    assert sent_texts == ["hello"] and sent_audio == [b"\x01\x02"]

    ctrl._on_command_results(
        [
            {"ok": True, "observed": {"via": "uia", "planned": "click"}},
            {"ok": False, "error": "blocked"},
        ]
    )
    monkeypatch.setattr(desktop_app.ConfirmDialog, "exec", lambda self: QtWidgets.QDialog.DialogCode.Accepted)
    ctrl._on_confirm_requested({"confirm_id": "cf1", "summary": "Send email?", "countdown_s": 5})
    assert sent_confirms == [("cf1", True)]

    ctrl._on_task_updated({"state": "running", "title": "Working"})
    ctrl._on_task_updated({"state": "done", "title": "Done"})
    ctrl._on_task_updated({"state": "error", "title": "Boom"})
    ctrl._on_client_stopped("Esc pressed twice")
    ctrl._clear_overlay()
    ctrl._stop_all()
    ctrl._on_brain_failed("boom")
    ctrl._on_brain_log("note: fallback active")
    ctrl._toggle_language()
    ctrl._toggle_topmost(False)

    # Opening Settings and changing ONLY an API key triggers Brain restart.
    brain_restarts = []
    monkeypatch.setattr(ctrl, "start_brain", lambda: brain_restarts.append(1))

    def _fake_settings_exec(dlg_self):
        ks.set("anthropic", "sk-ant-new-7777")
        return QtWidgets.QDialog.DialogCode.Accepted

    monkeypatch.setattr(desktop_app.SettingsDialog, "exec", _fake_settings_exec)
    ctrl._open_settings()
    assert brain_restarts == [1]

    ctrl.recorder._recording = True
    ctrl.shutdown()
    assert ctrl._shut_down is True
    qapp.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 10)


def test_effective_stt_for_demo_and_local_providers(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from freefall.desktop import brain_manager, secrets, settings

    # Demo and local planners must not make voice ask for an OpenAI key.
    assert settings.effective_stt("fake:demo", settings.DEFAULT_STT) == "fake:"
    assert settings.effective_stt("fake:scripted", settings.DEFAULT_STT) == "fake:"
    assert settings.effective_stt("ollama:qwen2.5vl:7b", settings.DEFAULT_STT) == "fake:"
    assert settings.effective_stt("lmstudio:local-model", settings.DEFAULT_STT) == "fake:"
    # Cloud planners keep the cloud default; an explicit STT is never overridden.
    assert settings.effective_stt("openai:gpt-5.4", settings.DEFAULT_STT) == settings.DEFAULT_STT
    assert (
        settings.effective_stt("openrouter:anthropic/claude-sonnet-4.6", settings.DEFAULT_STT) == settings.DEFAULT_STT
    )
    assert settings.effective_stt("ollama:qwen2.5vl:7b", "whisper-local") == "whisper-local"
    assert settings.effective_stt("fake:demo", "deepseek:asr") == "deepseek:asr"

    # The brain command line carries the effective STT spec.
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    bm = brain_manager.BrainManager(secrets.KeyStore(tmp_path / "keys.dpapi"))
    commands: list[list[str]] = []

    class _FakeProc:
        def __init__(self) -> None:
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO(b"")

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    def fake_popen(cmd, **kwargs):
        commands.append(list(cmd))
        return _FakeProc()

    monkeypatch.setattr(brain_manager.subprocess, "Popen", fake_popen)
    local = settings.DesktopSettings(provider="ollama:qwen2.5vl:7b")
    bm.start(local)
    assert commands[-1][commands[-1].index("--stt") + 1] == "fake:"
    bm.stop()

    local.provider = "openai:gpt-5.4"
    bm.start(local)
    assert commands[-1][commands[-1].index("--stt") + 1] == settings.DEFAULT_STT
    bm.stop()


def test_settings_dialog_stt_hint_and_onboarding_entry(tmp_path):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets

    from freefall.desktop import secrets, settings, ui

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["pytest"])
    s = settings.DesktopSettings(language="en", provider="fake:demo")
    ks = secrets.KeyStore(tmp_path / "keys.dpapi")
    dlg = ui.SettingsDialog(s, ks)
    assert dlg._stt_hint.isVisibleTo(dlg)
    assert "fake:" in dlg._stt_hint.text()
    dlg._provider_custom.setText("openai:gpt-5.4")
    assert not dlg._stt_hint.isVisibleTo(dlg)
    dlg._provider_custom.setText("lmstudio:local-model")
    assert dlg._stt_hint.isVisibleTo(dlg)
    dlg._stt_edit.setText("whisper-local")
    assert not dlg._stt_hint.isVisibleTo(dlg)
    dlg.close()

    dlg = ui.SettingsDialog(s, ks)
    assert dlg.show_onboarding is False
    dlg._run_onboarding_btn.click()
    assert dlg.show_onboarding is True
    assert dlg.result() == QtWidgets.QDialog.DialogCode.Accepted
    dlg.close()
    app.processEvents()


def test_onboarding_close_requires_explicit_accept_or_saved_settings(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets

    from freefall.desktop import app as desktop_app
    from freefall.desktop import secrets, settings as desktop_settings

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["pytest"])
    saved: list[object] = []
    monkeypatch.setattr(desktop_app, "save_settings", lambda s: saved.append(s))
    monkeypatch.setattr(desktop_app, "list_visible_windows", lambda *a, **k: [])
    monkeypatch.setattr(desktop_app.BrainManager, "start", lambda self, _s: None)
    monkeypatch.setattr(desktop_app.BrainManager, "stop", lambda self: None)
    monkeypatch.setattr(desktop_app.ClientBridge, "start_session", lambda self, **kw: True)
    monkeypatch.setattr(desktop_app.ClientBridge, "stop_session", lambda self: None)

    def rejected(_dlg):
        return QtWidgets.QDialog.DialogCode.Rejected

    def accepted(_dlg):
        return QtWidgets.QDialog.DialogCode.Accepted

    def controller(onboarding_exec) -> tuple:
        s = desktop_settings.DesktopSettings(language="en", provider="fake:demo")
        ks = secrets.KeyStore(tmp_path / "keys.dpapi")
        monkeypatch.setattr(desktop_app.OnboardingDialog, "exec", onboarding_exec)
        return desktop_app.DesktopController(qapp, settings=s, keystore=ks, skip_onboarding=False), s

    # 1. X / Esc / Rejected: onboarding stays pending and nothing is persisted.
    ctrl, s = controller(rejected)
    assert s.onboarding_done is False
    assert saved == []
    ctrl.shutdown()

    # 2. Explicit Demo (Accepted) completes onboarding.
    ctrl, s = controller(accepted)
    assert s.onboarding_done is True
    assert len(saved) == 1
    ctrl.shutdown()

    # 3. Saving settings completes a previously dismissed onboarding.
    ctrl, s = controller(rejected)
    base = len(saved)
    monkeypatch.setattr(desktop_app.SettingsDialog, "exec", accepted)
    ctrl._open_settings()
    assert s.onboarding_done is True
    assert len(saved) == base + 1
    ctrl.shutdown()

    # 4. The Settings entry reopens onboarding and only an explicit accept completes it.
    ctrl, s = controller(rejected)
    base = len(saved)
    shown: list[int] = []

    def accept_reopened(_dlg):
        shown.append(1)
        return QtWidgets.QDialog.DialogCode.Accepted

    monkeypatch.setattr(desktop_app.OnboardingDialog, "exec", accept_reopened)

    def show_onboarding_from_settings(dlg_self):
        dlg_self._request_onboarding()
        return dlg_self.result()

    monkeypatch.setattr(desktop_app.SettingsDialog, "exec", show_onboarding_from_settings)
    ctrl._open_settings()
    assert shown == [1]
    assert s.onboarding_done is True
    assert len(saved) == base + 1
    ctrl.shutdown()
    qapp.processEvents()


def test_hotkey_failure_keeps_old_and_pin_toggle_does_not_reregister(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import types

    from PySide6 import QtWidgets

    from freefall.desktop import app as desktop_app
    from freefall.desktop import secrets, settings as desktop_settings

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["pytest"])
    monkeypatch.setattr(desktop_app, "save_settings", lambda s: None)
    monkeypatch.setattr(desktop_app, "list_visible_windows", lambda *a, **k: [])
    monkeypatch.setattr(desktop_app.BrainManager, "start", lambda self, _s: None)
    monkeypatch.setattr(desktop_app.BrainManager, "stop", lambda self: None)
    monkeypatch.setattr(desktop_app.ClientBridge, "start_session", lambda self, **kw: True)
    monkeypatch.setattr(desktop_app.ClientBridge, "stop_session", lambda self: None)
    s = desktop_settings.DesktopSettings(language="en", provider="fake:demo", onboarding_done=True)
    ctrl = desktop_app.DesktopController(
        qapp, settings=s, keystore=secrets.KeyStore(tmp_path / "keys.dpapi"), skip_onboarding=True
    )
    old = s.hotkey
    calls: list[str] = []
    monkeypatch.setattr(ctrl.hotkey, "register", lambda spec: calls.append(spec) or False)
    monkeypatch.setattr(desktop_app, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(desktop_app.GlobalHotkeyFilter, "registered_spec", property(lambda self: old))
    s.hotkey = "F9"
    assert ctrl._register_hotkey() is False
    assert s.hotkey == old
    assert calls == ["F9"]
    last = ctrl.window._timeline.item(ctrl.window._timeline.count() - 1).text()
    assert "F9" in last and old in last

    # Toggling always-on-top must not touch the hotkey registration.
    before = list(calls)
    ctrl._toggle_topmost(False)
    assert calls == before
    ctrl.shutdown()
    qapp.processEvents()


def test_hotkey_registration_keeps_old_slot_and_releases_hold(monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import types

    from PySide6 import QtWidgets

    from freefall.desktop import hotkey as hotkey_module

    QtWidgets.QApplication.instance() or QtWidgets.QApplication(["pytest"])

    class _Widget:
        def winId(self):
            return 0x1234

    class _User32:
        def __init__(self):
            self.registered: dict[int, tuple[int, int]] = {}
            self.fail = False
            self.registers = 0
            self.unregisters = 0

        def RegisterHotKey(self, hwnd, hid, mods, vk):
            self.registers += 1
            if self.fail:
                return 0
            self.registered[hid] = (mods, vk)
            return 1

        def UnregisterHotKey(self, hwnd, hid):
            self.unregisters += 1
            self.registered.pop(hid, None)
            return 1

    user32 = _User32()
    monkeypatch.setattr(hotkey_module, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(hotkey_module.ctypes, "windll", types.SimpleNamespace(user32=user32), raising=False)
    pressed: list[str] = []
    released: list[str] = []
    hk = hotkey_module.GlobalHotkeyFilter(
        lambda: pressed.append("press"), lambda: released.append("release"), _Widget()
    )
    assert hk.registered_spec is None
    assert hk.register("Ctrl+Alt+Space") is True
    first_id = hk._current_id
    assert hk.registered_spec == "Ctrl+Alt+Space"
    expected_mods = hotkey_module.MOD_CONTROL | hotkey_module.MOD_ALT | hotkey_module.MOD_NOREPEAT
    assert user32.registered[first_id] == (expected_mods, hotkey_module.VK_SPACE)

    # A failed switch leaves the working registration and reported spec untouched.
    user32.fail = True
    assert hk.register("F9") is False
    assert hk.registered_spec == "Ctrl+Alt+Space"
    assert set(user32.registered) == {first_id}
    assert user32.unregisters == 0
    user32.fail = False

    # A successful switch only then frees the old slot.
    assert hk.register("F9") is True
    assert hk.registered_spec == "F9"
    assert set(user32.registered) == {hk._current_id}
    assert hk._current_id != first_id
    assert user32.unregisters == 1

    # Invalid specs and re-selecting the active spec are safe no-ops.
    assert hk.register("Win+Z") is False
    assert hk.registered_spec == "F9"
    before = (user32.registers, user32.unregisters)
    assert hk.register("F9") is True
    assert (user32.registers, user32.unregisters) == before
    assert set(user32.registered) == {hk._current_id}

    # Unregistering mid-hold must first end the hold (stop the recording).
    hk._holding = True
    hk.unregister()
    assert released == ["release"]
    assert hk.registered_spec is None
    assert user32.registered == {}
    assert pressed == []


def test_brain_manager_post_ready_exit_fails_and_stop_is_quiet(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from freefall.desktop import brain_manager, secrets

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    bm = brain_manager.BrainManager(secrets.KeyStore(tmp_path / "keys.dpapi"))
    bm._log_path = tmp_path / "brain_post_ready.log"

    class _Proc:
        def __init__(self, data: bytes, code: int):
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO(data)
            self._code = code

        def wait(self, timeout=None):
            return self._code

    ready_urls: list[str] = []
    fails: list[str] = []
    bm.ready.connect(ready_urls.append)
    bm.failed.connect(fails.append)
    url = "ws://127.0.0.1:8765/v1/session"

    # A brain that was ready and then dies must surface a failure with code/error.
    bm._watch_output(
        _Proc(b"brain listening on ws://127.0.0.1:8765/v1/session\nnoise\nerror: brain crashed\n", 1),
        url,
    )
    assert ready_urls == [url]
    assert len(fails) == 1
    assert "code 1" in fails[0] and "brain crashed" in fails[0]
    fails.clear()

    # A deliberate stop (shutdown / settings restart) must not be reported.
    bm._ready_emitted = False
    bm._stopping = True
    bm._watch_output(_Proc(b"error: port 8765 is already in use\n", 2), url)
    assert fails == []
    assert ready_urls == [url]
    bm._stopping = False

    # A reader left over from before a restart (older generation) stays quiet.
    bm._generation = 7
    bm._watch_output(_Proc(b"", 1), url, generation=6)
    assert fails == []


def test_controller_post_ready_brain_failure_stops_without_starting_a_client(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets

    from freefall.desktop import app as desktop_app
    from freefall.desktop import secrets, settings as desktop_settings

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["pytest"])
    monkeypatch.setattr(desktop_app, "save_settings", lambda s: None)
    monkeypatch.setattr(desktop_app, "list_visible_windows", lambda *a, **k: [])
    monkeypatch.setattr(desktop_app.BrainManager, "start", lambda self, _s: None)
    monkeypatch.setattr(desktop_app.BrainManager, "stop", lambda self: None)
    monkeypatch.setattr(desktop_app.ClientBridge, "stop_session", lambda self: None)
    started: list[dict] = []
    monkeypatch.setattr(
        desktop_app.ClientBridge,
        "start_session",
        lambda self, **kw: (started.append(kw), True)[1],
    )
    s = desktop_settings.DesktopSettings(language="en", provider="fake:demo", onboarding_done=True)
    ctrl = desktop_app.DesktopController(
        qapp, settings=s, keystore=secrets.KeyStore(tmp_path / "keys.dpapi"), skip_onboarding=True
    )
    ctrl._on_brain_ready("ws://127.0.0.1:8765/v1/session")
    assert len(started) == 1
    ctrl._on_brain_failed("brain exited with code 1 after it was ready: error: brain crashed")
    assert ctrl._brain_ready is False
    assert "Brain Error" in ctrl.window._brain_pill.text()
    assert "Stopped" in ctrl.window._session_pill.text()
    # Typing after the failure queues the text but must not spawn a new client.
    ctrl._run_text("hello")
    assert len(started) == 1
    ctrl.shutdown()
    qapp.processEvents()


def test_brain_manager_busy_port_reports_failure_without_announcing_ready(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import socket
    import time

    from PySide6 import QtWidgets

    from freefall.desktop import brain_manager, secrets
    from freefall.desktop import settings as desktop_settings

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["pytest"])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("FREEFALL_EXIT_WITH_APP", raising=False)

    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen(1)
    port = busy.getsockname()[1]
    s = desktop_settings.DesktopSettings(
        language="en", provider="fake:demo", decider="local", stt="fake:", port=port, onboarding_done=True
    )
    bm = brain_manager.BrainManager(secrets.KeyStore(tmp_path / "keys.dpapi"))
    ready: list[str] = []
    fails: list[str] = []
    bm.ready.connect(ready.append)
    bm.failed.connect(fails.append)
    try:
        bm.start(s)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not fails:
            qapp.processEvents()
            time.sleep(0.02)
        assert ready == []
        assert fails and "already in use" in fails[0]
    finally:
        busy.close()
        bm.stop()
        qapp.processEvents()
