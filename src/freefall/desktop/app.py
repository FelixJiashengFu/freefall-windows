"""Main Freefall Windows Desktop Companion application orchestrator."""

from __future__ import annotations

import sys

from PySide6 import QtCore, QtGui, QtWidgets

from .audio import PushToTalkRecorder
from .brain_manager import BrainManager
from .client_bridge import ClientBridge, list_visible_windows
from .hotkey import GlobalHotkeyFilter
from .i18n import tr
from .overlay import OverlayWindow
from .secrets import KeyStore
from .settings import DesktopSettings, load_settings, save_settings
from .ui import ConfirmDialog, MainWindow, OnboardingDialog, SettingsDialog


class DesktopController(QtCore.QObject):
    """Connects BrainManager, ClientBridge, OverlayWindow, audio, hotkey & UI."""

    def __init__(
        self,
        app: QtWidgets.QApplication,
        *,
        settings: DesktopSettings | None = None,
        keystore: KeyStore | None = None,
        fake_client: bool = False,
        skip_onboarding: bool = False,
    ):
        super().__init__(app)
        self._app = app
        self._settings = settings or load_settings()
        self._keystore = keystore or KeyStore()
        self._fake_client = fake_client
        self._brain_ready = False
        self._shut_down = False
        self._pending_texts: list[str] = []
        self._pending_audio: list[bytes] = []

        self.overlay = OverlayWindow()
        self.window = MainWindow(self._settings)
        self.brain = BrainManager(self._keystore, self)
        self.client = ClientBridge(self)
        self.recorder = PushToTalkRecorder()
        self.hotkey = GlobalHotkeyFilter(self._on_ptt_start, self._on_ptt_stop, self.window)
        self._app.installNativeEventFilter(self.hotkey)

        self._tray = self._create_tray()
        self._wire_signals()

        self.refresh_windows()
        self.window.set_session_status("idle")
        self.window.append_log(tr(self._settings.language, "log_ready", hotkey=self._settings.hotkey), "info")
        self._register_hotkey()
        if self._keystore.last_error:
            self.window.append_log(tr(self._settings.language, "log_keystore_corrupt"), "warn")

        if not skip_onboarding and not self._settings.onboarding_done:
            self._show_onboarding()

        self.window.show()
        self.start_brain()

    def _create_tray(self) -> QtWidgets.QSystemTrayIcon | None:
        if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            return None
        pix = QtGui.QPixmap(32, 32)
        pix.fill(QtGui.QColor("#2563eb"))
        p = QtGui.QPainter(pix)
        p.setPen(QtGui.QColor("#ffffff"))
        p.setFont(QtGui.QFont("Segoe UI", 16, QtGui.QFont.Weight.Bold))
        p.drawText(pix.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "F")
        p.end()
        tray = QtWidgets.QSystemTrayIcon(QtGui.QIcon(pix), self.window)
        menu = QtWidgets.QMenu(self.window)
        self._tray_menu = menu
        a_show = menu.addAction(tr(self._settings.language, "tray_show"))
        a_clear = menu.addAction(tr(self._settings.language, "tray_clear"))
        menu.addSeparator()
        a_quit = menu.addAction(tr(self._settings.language, "tray_quit"))
        a_show.triggered.connect(self._show_window)
        a_clear.triggered.connect(self._clear_overlay)
        a_quit.triggered.connect(self.shutdown)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: (
                self._show_window() if reason == QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick else None
            )
        )
        tray.show()
        return tray

    def _wire_signals(self) -> None:
        self.brain.ready.connect(self._on_brain_ready)
        self.brain.failed.connect(self._on_brain_failed)
        self.brain.log_line.connect(self._on_brain_log)

        self.client.session_created.connect(self._on_session_created)
        self.client.disclosure.connect(lambda text: self.window.append_log(text, "warn"))
        self.client.label_updated.connect(lambda lbl: self.window.append_log(f"• {lbl}", "info"))
        self.client.said.connect(lambda txt: self.window.append_log(f"Freefall: {txt}", "say"))
        self.client.command_results.connect(self._on_command_results)
        self.client.confirm_requested.connect(self._on_confirm_requested)
        self.client.overlay_draw.connect(self.overlay.add_draw)
        self.client.overlay_clear.connect(lambda _by: self.overlay.clear())
        self.client.task_updated.connect(self._on_task_updated)
        self.client.stopped.connect(self._on_client_stopped)
        self.client.error.connect(lambda msg: self.window.append_log(f"Error: {msg}", "error"))

        self.window.request_run_text.connect(self._run_text)
        self.window.request_mode_change.connect(self._restart_client_session)
        self.window.request_clear_overlay.connect(self._clear_overlay)
        self.window.request_stop_all.connect(self._stop_all)
        self.window.request_ptt_start.connect(self._on_ptt_start)
        self.window.request_ptt_stop.connect(self._on_ptt_stop)
        self.window.request_refresh_windows.connect(self.refresh_windows)
        self.window.request_open_settings.connect(self._open_settings)
        self.window.request_toggle_lang.connect(self._toggle_language)
        self.window.request_toggle_top.connect(self._toggle_topmost)
        self.window.request_quit.connect(self.shutdown)

    def _register_hotkey(self) -> bool:
        wanted = self._settings.hotkey
        if self.hotkey.register(wanted):
            return True
        if sys.platform != "win32":
            return False
        current = self.hotkey.registered_spec
        if current:
            self._settings.hotkey = current
            self.window.append_log(tr(self._settings.language, "log_hotkey_kept", hotkey=wanted, old=current), "warn")
            self.window.set_recording(self.recorder.is_recording)
        else:
            self.window.append_log(tr(self._settings.language, "log_hotkey_failed", hotkey=wanted), "warn")
        return False

    def _show_onboarding(self) -> None:
        dlg = OnboardingDialog(self._settings.language, self.window)
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        if dlg.open_settings:
            self._open_settings()
            return
        self._mark_onboarding_done()

    def _mark_onboarding_done(self) -> None:
        if self._settings.onboarding_done:
            return
        self._settings.onboarding_done = True
        save_settings(self._settings)

    def start_brain(self) -> None:
        self._brain_ready = False
        self.window.set_brain_status("starting")
        self.window.set_session_status("connecting")
        self.brain.start(self._settings)

    def refresh_windows(self) -> None:
        self.window.set_windows(list_visible_windows())

    def _show_window(self) -> None:
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def _on_brain_ready(self, _ws_url: str) -> None:
        self._brain_ready = True
        self.window.set_brain_status("ready", self._settings.brain_ws_url())
        self._ensure_client_started()

    def _on_brain_failed(self, err: str) -> None:
        self._brain_ready = False
        self._pending_texts.clear()
        self._pending_audio.clear()
        self.window.set_brain_status("error", err)
        self.window.set_session_status("stopped", err)
        self.window.append_log(f"Brain error: {err}", "error")

    def _on_brain_log(self, line: str) -> None:
        if line.startswith("note:") or line.startswith("error:"):
            self.window.append_log(line, "warn" if line.startswith("note:") else "error")

    def _ensure_client_started(self) -> None:
        if not self._brain_ready:
            return
        mode = self.window.current_mode()
        private = self.window.selected_private_app()
        if mode == "background" and not private:
            self.window.append_log(tr(self._settings.language, "need_private_app"), "warn")
            return
        if not self.client.is_running():
            self.window.set_session_status("connecting")
            started = self.client.start_session(
                brain_url=self._settings.brain_ws_url(),
                mode=mode,
                drive_consent=(mode == "drive" and self._settings.drive_consented),
                private=private,
                enable_draw=True,
                fake=self._fake_client,
            )
            if not started:
                self._pending_texts.clear()
                self._pending_audio.clear()
                self.window.set_session_status("stopped")

    def _restart_client_session(self, mode: str, private_app: object) -> None:
        save_settings(self._settings)
        self.overlay.clear()
        self.client.stop_session()
        if not self._brain_ready:
            return
        priv = str(private_app) if private_app else None
        if mode == "background" and not priv:
            self.window.set_session_status("idle")
            return
        self.window.set_session_status("connecting")
        started = self.client.start_session(
            brain_url=self._settings.brain_ws_url(),
            mode=mode,
            drive_consent=(mode == "drive" and self._settings.drive_consented),
            private=priv,
            enable_draw=True,
            fake=self._fake_client,
        )
        if not started:
            self.window.set_session_status("stopped")

    def _on_session_created(self, ev: dict) -> None:
        self.window.set_session_status("active", str(ev.get("session") or ""))
        self.window.append_log(f"Session {ev.get('session')} ({ev.get('provider')})", "ok")
        for txt in self._pending_texts:
            self.client.send_text(txt)
        self._pending_texts.clear()
        for pcm in self._pending_audio:
            self.client.send_audio_pcm(pcm)
        self._pending_audio.clear()

    def _run_text(self, text: str) -> None:
        if not self.client.is_running():
            self._pending_texts.append(text)
            self._ensure_client_started()
            return
        self.client.send_text(text)

    def _on_command_results(self, results: list) -> None:
        for r in results:
            ok = r.get("ok")
            if ok:
                obs = r.get("observed") or {}
                via = obs.get("via", "ok")
                planned = obs.get("planned")
                msg = f"✓ {via}" + (f" {planned}" if planned else "")
                self.window.append_log(msg, "ok")
            else:
                self.window.append_log(f"✗ {r.get('error')}", "error")

    def _on_confirm_requested(self, req: dict) -> None:
        cid = str(req.get("confirm_id") or "")
        summary = str(req.get("summary") or "")
        countdown = float(req.get("countdown_s") or 60.0)
        dlg = ConfirmDialog(self._settings.language, summary, countdown, self.window)
        approved = dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted
        self.client.send_confirm_reply(cid, approved)

    def _on_task_updated(self, ev: dict) -> None:
        state = str(ev.get("state") or "")
        title = str(ev.get("title") or "")
        if state == "running":
            self.window.set_session_status("running", title)
            if title:
                self.window.append_log(f"[running] {title}", "info")
        elif state in ("done", "stopped"):
            self.window.set_session_status("active" if self.client.is_running() else "stopped")
            self.window.append_log(f"[{state}] {title}", "ok" if state == "done" else "warn")
        elif state == "error":
            self.window.set_session_status("active" if self.client.is_running() else "stopped")
            self.window.append_log(f"[error] {title}", "error")

    def _on_client_stopped(self, reason: str) -> None:
        self.overlay.clear()
        self.window.set_session_status("stopped", reason)
        self.window.append_log(f"Client stopped: {reason}", "warn")

    def _clear_overlay(self) -> None:
        self.overlay.clear()
        self.client.clear_drawings()
        self.window.append_log(tr(self._settings.language, "log_overlay_cleared"), "info")

    def _stop_all(self) -> None:
        self._pending_texts.clear()
        self._pending_audio.clear()
        self.overlay.clear()
        self.client.stop_session()
        self.window.set_session_status("stopped")
        self.window.append_log("STOPPED", "warn")

    def _on_ptt_start(self) -> None:
        if self.recorder.is_recording:
            return
        try:
            self.recorder.start()
            self.window.set_recording(True)
        except Exception as exc:
            self.window.set_recording(False)
            self.window.append_log(tr(self._settings.language, "log_mic_err", err=exc), "error")

    def _on_ptt_stop(self) -> None:
        if not self.recorder.is_recording:
            return
        self.window.set_recording(False)
        pcm = self.recorder.stop()
        if not pcm:
            return
        if not self.client.is_running():
            self._pending_audio.append(pcm)
            self._ensure_client_started()
            return
        self.client.send_audio_pcm(pcm)

    def _brain_config_snapshot(self) -> tuple:
        return (
            self._settings.port,
            self._settings.provider,
            self._settings.decider,
            self._settings.stt,
            self._settings.stt_language,
            self._settings.ollama_base_url,
            self._settings.lmstudio_base_url,
            self._keystore.fingerprint(),
        )

    def _open_settings(self) -> None:
        old_brain_cfg = self._brain_config_snapshot()
        old_hotkey = self._settings.hotkey
        old_top = self._settings.always_on_top
        dlg = SettingsDialog(self._settings, self._keystore, self.window)
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        if getattr(dlg, "show_onboarding", False):
            self._show_onboarding()
            return
        if self._settings.always_on_top != old_top:
            self.window.set_topmost(self._settings.always_on_top)
        if self._settings.hotkey != old_hotkey:
            self._register_hotkey()
        self._settings.onboarding_done = True
        save_settings(self._settings)
        self.window.retranslate()
        if self._brain_config_snapshot() != old_brain_cfg:
            self.window.append_log(tr(self._settings.language, "log_keys_restarted"), "info")
            self.client.stop_session()
            self.start_brain()

    def _toggle_language(self) -> None:
        self._settings.language = "en" if self._settings.language == "zh" else "zh"
        save_settings(self._settings)
        self.window.retranslate()

    def _toggle_topmost(self, on_top: bool) -> None:
        self._settings.always_on_top = on_top
        save_settings(self._settings)
        self.window.set_topmost(on_top)

    def shutdown(self) -> None:
        if self._shut_down:
            return
        self._shut_down = True
        self._pending_texts.clear()
        self._pending_audio.clear()
        if self.recorder.is_recording:
            self.recorder.stop()
        self.hotkey.unregister()
        self.overlay.clear()
        self.overlay.close()
        self.client.stop_session()
        self.brain.stop()
        if self._tray is not None:
            self._tray.hide()
        self.window.prepare_quit()
        self.window.close()
        self._app.quit()


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    fake_client = "--fake" in args
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    ctrl = DesktopController(app, fake_client=fake_client)
    app.aboutToQuit.connect(ctrl.shutdown)
    return int(app.exec())
