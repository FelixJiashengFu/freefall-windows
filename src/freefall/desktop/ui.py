"""PySide6 Windows 11 desktop UI for Freefall: Companion window, modals & tray."""

from __future__ import annotations

import subprocess
import sys
import threading

from PySide6 import QtCore, QtGui, QtWidgets

from .i18n import tr
from .secrets import VENDOR_ENV, KeyStore
from .settings import (
    DEFAULT_STT,
    VALID_HOTKEYS,
    DesktopSettings,
    PROVIDER_PRESETS,
    effective_stt,
    is_valid_http_url,
)

APP_STYLESHEET = """
QWidget {
    background-color: #0f1117;
    color: #e2e8f0;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #161b24;
    border: 1px solid #262d3d;
    border-radius: 10px;
}
QLineEdit, QComboBox, QSpinBox, QTextEdit {
    background-color: #11151d;
    border: 1px solid #2d3648;
    border-radius: 7px;
    padding: 6px 10px;
    color: #f8fafc;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid #3b82f6;
}
QPushButton {
    background-color: #1e2533;
    border: 1px solid #303a4f;
    border-radius: 7px;
    padding: 6px 12px;
    color: #e2e8f0;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #293246;
}
QPushButton#PrimaryBtn {
    background-color: #2563eb;
    border-color: #3b82f6;
    color: #ffffff;
}
QPushButton#PrimaryBtn:hover {
    background-color: #1d4ed8;
}
QPushButton#DangerBtn {
    background-color: #991b1b;
    border-color: #dc2626;
    color: #ffffff;
}
QPushButton#DangerBtn:hover {
    background-color: #b91c1c;
}
QPushButton#PttBtn {
    background-color: #1e293b;
    border: 1px solid #38bdf8;
    color: #e0f2fe;
}
QPushButton#PttBtn[recording="true"] {
    background-color: #dc2626;
    border-color: #f87171;
    color: #ffffff;
}
QPushButton#ModePill {
    background-color: #161b24;
    border: 1px solid #2a3346;
    border-radius: 14px;
    padding: 5px 12px;
    font-size: 12px;
}
QPushButton#ModePill:checked[mode="dry-run"] {
    background-color: #1e3a8a;
    border-color: #60a5fa;
    color: #eff6ff;
}
QPushButton#ModePill:checked[mode="guide"] {
    background-color: #4c1d95;
    border-color: #a78bfa;
    color: #f5f3ff;
}
QPushButton#ModePill:checked[mode="background"] {
    background-color: #064e3b;
    border-color: #34d399;
    color: #ecfdf5;
}
QPushButton#ModePill:checked[mode="drive"] {
    background-color: #78350f;
    border-color: #fbbf24;
    color: #fffbeb;
}
QListWidget#Timeline {
    background-color: #0b0e14;
    border: 1px solid #222938;
    border-radius: 8px;
    padding: 6px;
}
QTabWidget::pane {
    border: 1px solid #262d3d;
    border-radius: 8px;
}
QTabBar::tab {
    background: #161b24;
    padding: 7px 14px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 4px;
}
QTabBar::tab:selected {
    background: #2563eb;
    color: #ffffff;
}
"""


class ConfirmDialog(QtWidgets.QDialog):
    """Always-on-top interactive confirmation modal with countdown timer."""

    def __init__(self, lang: str, summary: str, countdown_s: float, parent=None):
        super().__init__(parent)
        self._lang = lang
        self._remaining = max(1, int(round(countdown_s)))
        self.setWindowTitle(tr(lang, "confirm_title"))
        self.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)
        self.setModal(True)
        self.setMinimumWidth(400)
        self.setStyleSheet(APP_STYLESHEET)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(12)
        title = QtWidgets.QLabel(tr(lang, "confirm_title"))
        title.setStyleSheet("font-size: 16px; font-weight: 700; color: #fbbf24;")
        lay.addWidget(title)

        body = QtWidgets.QLabel(summary)
        body.setWordWrap(True)
        body.setStyleSheet("background: #161b24; border: 1px solid #303a4f; border-radius: 8px; padding: 10px;")
        lay.addWidget(body)

        self._timer_lbl = QtWidgets.QLabel(tr(lang, "confirm_countdown", sec=self._remaining))
        self._timer_lbl.setStyleSheet("color: #94a3b8;")
        lay.addWidget(self._timer_lbl)

        btns = QtWidgets.QHBoxLayout()
        deny_btn = QtWidgets.QPushButton(tr(lang, "confirm_deny"))
        approve_btn = QtWidgets.QPushButton(tr(lang, "confirm_approve"))
        approve_btn.setObjectName("PrimaryBtn")
        deny_btn.clicked.connect(self.reject)
        approve_btn.clicked.connect(self.accept)
        btns.addStretch(1)
        btns.addWidget(deny_btn)
        btns.addWidget(approve_btn)
        lay.addLayout(btns)

        self._tick = QtCore.QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()

    def _on_tick(self) -> None:
        self._remaining -= 1
        if self._remaining <= 0:
            self._tick.stop()
            self.reject()
            return
        self._timer_lbl.setText(tr(self._lang, "confirm_countdown", sec=self._remaining))


class DriveConsentDialog(QtWidgets.QDialog):
    """Explicit consent modal before enabling Drive real-input mode."""

    def __init__(self, lang: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr(lang, "drive_consent_title"))
        self.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)
        self.setModal(True)
        self.setMinimumWidth(480)
        self.setStyleSheet(APP_STYLESHEET)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(12)
        head = QtWidgets.QLabel(tr(lang, "drive_consent_title"))
        head.setStyleSheet("font-size: 16px; font-weight: 700; color: #fbbf24;")
        lay.addWidget(head)

        body = QtWidgets.QLabel(tr(lang, "drive_consent_body"))
        body.setWordWrap(True)
        lay.addWidget(body)

        btns = QtWidgets.QHBoxLayout()
        cancel_btn = QtWidgets.QPushButton(tr(lang, "drive_consent_cancel"))
        accept_btn = QtWidgets.QPushButton(tr(lang, "drive_consent_accept"))
        accept_btn.setObjectName("PrimaryBtn")
        cancel_btn.clicked.connect(self.reject)
        accept_btn.clicked.connect(self.accept)
        btns.addStretch(1)
        btns.addWidget(cancel_btn)
        btns.addWidget(accept_btn)
        lay.addLayout(btns)


class OnboardingDialog(QtWidgets.QDialog):
    """First-run privacy disclosure and quick-start choice."""

    def __init__(self, lang: str, parent=None):
        super().__init__(parent)
        self.open_settings = False
        self.setWindowTitle(tr(lang, "onboarding_title"))
        self.setMinimumWidth(520)
        self.setStyleSheet(APP_STYLESHEET)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(14)
        head = QtWidgets.QLabel(tr(lang, "onboarding_title"))
        head.setStyleSheet("font-size: 18px; font-weight: 700; color: #60a5fa;")
        lay.addWidget(head)

        body = QtWidgets.QLabel(tr(lang, "onboarding_body"))
        body.setWordWrap(True)
        lay.addWidget(body)

        btns = QtWidgets.QHBoxLayout()
        cfg_btn = QtWidgets.QPushButton(tr(lang, "onboarding_config"))
        demo_btn = QtWidgets.QPushButton(tr(lang, "onboarding_demo"))
        demo_btn.setObjectName("PrimaryBtn")
        cfg_btn.clicked.connect(self._go_settings)
        demo_btn.clicked.connect(self.accept)
        btns.addStretch(1)
        btns.addWidget(cfg_btn)
        btns.addWidget(demo_btn)
        lay.addLayout(btns)

    def _go_settings(self) -> None:
        self.open_settings = True
        self.accept()


class SettingsDialog(QtWidgets.QDialog):
    """Settings modal covering models, DPAPI API keys, hotkey, and `freefall doctor`."""

    _doctor_finished = QtCore.Signal(str)

    def __init__(self, settings: DesktopSettings, keystore: KeyStore, parent=None):
        super().__init__(parent)
        self.show_onboarding = False
        self._settings = settings
        self._keystore = keystore
        self._lang = settings.language
        self._doctor_running = False
        self._doctor_finished.connect(self._on_doctor_done)
        self.setWindowTitle(tr(self._lang, "settings_title"))
        self.setMinimumSize(560, 460)
        self.setStyleSheet(APP_STYLESHEET)

        root = QtWidgets.QVBoxLayout(self)
        tabs = QtWidgets.QTabWidget()
        root.addWidget(tabs)

        # Tab 1: Model & Voice
        t_models = QtWidgets.QWidget()
        f1 = QtWidgets.QFormLayout(t_models)
        self._provider_combo = QtWidgets.QComboBox()
        for spec, label in PROVIDER_PRESETS:
            self._provider_combo.addItem(label, spec)
        self._provider_custom = QtWidgets.QLineEdit(settings.provider)
        idx = self._provider_combo.findData(settings.provider)
        if idx >= 0:
            self._provider_combo.setCurrentIndex(idx)
        self._provider_combo.currentIndexChanged.connect(
            lambda i: self._provider_custom.setText(str(self._provider_combo.itemData(i) or ""))
        )
        self._decider_edit = QtWidgets.QLineEdit(settings.decider)
        self._stt_edit = QtWidgets.QLineEdit(settings.stt)
        self._stt_lang = QtWidgets.QComboBox()
        for code, lbl in [("", "Auto"), ("zh", "中文 (zh)"), ("en", "English (en)")]:
            self._stt_lang.addItem(lbl, code)
        s_idx = self._stt_lang.findData(settings.stt_language)
        if s_idx >= 0:
            self._stt_lang.setCurrentIndex(s_idx)
        self._ollama_url = QtWidgets.QLineEdit(settings.ollama_base_url)
        self._lmstudio_url = QtWidgets.QLineEdit(settings.lmstudio_base_url)

        f1.addRow(tr(self._lang, "lbl_provider"), self._provider_combo)
        f1.addRow(tr(self._lang, "lbl_custom_provider"), self._provider_custom)
        f1.addRow(tr(self._lang, "lbl_decider"), self._decider_edit)
        f1.addRow(tr(self._lang, "lbl_stt"), self._stt_edit)
        self._stt_hint = QtWidgets.QLabel()
        self._stt_hint.setWordWrap(True)
        self._stt_hint.setStyleSheet("color: #fbbf24; font-size: 11px;")
        f1.addRow("", self._stt_hint)
        self._stt_edit.textChanged.connect(self._refresh_stt_hint)
        self._provider_custom.textChanged.connect(self._refresh_stt_hint)
        f1.addRow(tr(self._lang, "lbl_stt_lang"), self._stt_lang)
        f1.addRow(tr(self._lang, "lbl_ollama"), self._ollama_url)
        f1.addRow(tr(self._lang, "lbl_lmstudio"), self._lmstudio_url)
        tabs.addTab(t_models, tr(self._lang, "tab_models"))

        # Tab 2: DPAPI API Keys
        t_keys = QtWidgets.QWidget()
        l_keys = QtWidgets.QVBoxLayout(t_keys)
        hint = QtWidgets.QLabel(tr(self._lang, "keys_hint"))
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #94a3b8;")
        l_keys.addWidget(hint)
        form_keys = QtWidgets.QFormLayout()
        masked = keystore.masked_summary()
        self._key_inputs: dict[str, tuple[QtWidgets.QLineEdit, QtWidgets.QCheckBox]] = {}
        for vendor, env_name in VENDOR_ENV.items():
            row_w = QtWidgets.QWidget()
            row_l = QtWidgets.QHBoxLayout(row_w)
            row_l.setContentsMargins(0, 0, 0, 0)
            edit = QtWidgets.QLineEdit()
            edit.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
            edit.setPlaceholderText(masked.get(vendor) or f"{env_name} (not set)")
            clr = QtWidgets.QCheckBox(tr(self._lang, "clear_key"))
            row_l.addWidget(edit, 1)
            row_l.addWidget(clr)
            self._key_inputs[vendor] = (edit, clr)
            form_keys.addRow(vendor, row_w)
        l_keys.addLayout(form_keys)
        l_keys.addStretch(1)
        tabs.addTab(t_keys, tr(self._lang, "tab_keys"))

        # Tab 3: Hotkey & System
        t_gen = QtWidgets.QWidget()
        f3 = QtWidgets.QFormLayout(t_gen)
        self._hotkey_combo = QtWidgets.QComboBox()
        for hk in VALID_HOTKEYS:
            self._hotkey_combo.addItem(hk, hk)
        hk_idx = self._hotkey_combo.findData(settings.hotkey)
        if hk_idx >= 0:
            self._hotkey_combo.setCurrentIndex(hk_idx)
        self._port_spin = QtWidgets.QSpinBox()
        self._port_spin.setRange(1024, 65535)
        self._port_spin.setValue(settings.port)
        self._top_chk = QtWidgets.QCheckBox(tr(self._lang, "lbl_top"))
        self._top_chk.setChecked(settings.always_on_top)
        self._run_onboarding_btn = QtWidgets.QPushButton(tr(self._lang, "run_onboarding"))
        self._run_onboarding_btn.setAutoDefault(False)
        self._run_onboarding_btn.clicked.connect(self._request_onboarding)
        f3.addRow(tr(self._lang, "lbl_hotkey"), self._hotkey_combo)
        f3.addRow(tr(self._lang, "lbl_port"), self._port_spin)
        f3.addRow("", self._top_chk)
        f3.addRow("", self._run_onboarding_btn)
        tabs.addTab(t_gen, tr(self._lang, "tab_general"))

        # Tab 4: Doctor
        t_doc = QtWidgets.QWidget()
        l_doc = QtWidgets.QVBoxLayout(t_doc)
        self._doc_btn = QtWidgets.QPushButton(tr(self._lang, "run_doctor"))
        self._doc_out = QtWidgets.QTextEdit()
        self._doc_out.setReadOnly(True)
        self._doc_btn.clicked.connect(self._run_doctor)
        l_doc.addWidget(self._doc_btn)
        l_doc.addWidget(self._doc_out, 1)
        tabs.addTab(t_doc, tr(self._lang, "tab_doctor"))

        # Buttons
        btns = QtWidgets.QHBoxLayout()
        cancel_btn = QtWidgets.QPushButton(tr(self._lang, "cancel"))
        save_btn = QtWidgets.QPushButton(tr(self._lang, "save_apply"))
        save_btn.setObjectName("PrimaryBtn")
        cancel_btn.clicked.connect(self.reject)
        save_btn.clicked.connect(self._save)
        star_btn = QtWidgets.QPushButton(tr(self._lang, "star_project"))
        star_btn.setAutoDefault(False)
        star_btn.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl("https://github.com/FelixJiashengFu/freefall-windows"))
        )
        btns.addWidget(star_btn)
        btns.addStretch(1)
        btns.addWidget(cancel_btn)
        btns.addWidget(save_btn)
        root.addLayout(btns)
        self._refresh_stt_hint()

    def _refresh_stt_hint(self) -> None:
        provider = self._provider_custom.text().strip() or str(self._provider_combo.currentData() or "")
        stt = self._stt_edit.text().strip() or DEFAULT_STT
        scripted = effective_stt(provider, stt) != stt
        self._stt_hint.setText(tr(self._lang, "stt_scripted_hint", stt="fake:") if scripted else "")
        self._stt_hint.setVisible(scripted)

    def _request_onboarding(self) -> None:
        self.show_onboarding = True
        self.accept()

    def _run_doctor(self) -> None:
        if self._doctor_running:
            return
        self._doctor_running = True
        self._doc_btn.setEnabled(False)
        self._doc_out.setPlainText(tr(self._lang, "doctor_running"))
        env = QtCore.QProcessEnvironment.systemEnvironment().toStringList()
        env_map = dict(item.split("=", 1) for item in env if "=" in item)
        key_env, _ = self._keystore.child_env()
        env_map.update(key_env)

        def worker() -> None:
            try:
                res = subprocess.run(
                    [sys.executable, "-m", "freefall.cli", "doctor"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env_map,
                    timeout=15,
                    creationflags=0x08000000 if sys.platform == "win32" else 0,
                )
                output = (res.stdout or "") + (res.stderr or "")
            except (OSError, subprocess.SubprocessError) as exc:
                output = str(exc)
            self._doctor_finished.emit(output)

        threading.Thread(target=worker, name="freefall-doctor", daemon=True).start()

    def _on_doctor_done(self, output: str) -> None:
        self._doctor_running = False
        self._doc_btn.setEnabled(True)
        self._doc_out.setPlainText(output)

    def _save(self) -> None:
        ollama = self._ollama_url.text().strip() or "http://127.0.0.1:11434/v1"
        lmstudio = self._lmstudio_url.text().strip() or "http://127.0.0.1:1234/v1"
        if not is_valid_http_url(ollama) or not is_valid_http_url(lmstudio):
            QtWidgets.QMessageBox.warning(self, tr(self._lang, "settings_title"), tr(self._lang, "invalid_url"))
            return
        spec = self._provider_custom.text().strip()
        if spec:
            self._settings.provider = spec
        self._settings.decider = self._decider_edit.text().strip() or "local"
        self._settings.stt = self._stt_edit.text().strip() or DEFAULT_STT
        self._settings.stt_language = str(self._stt_lang.currentData() or "")
        self._settings.ollama_base_url = ollama
        self._settings.lmstudio_base_url = lmstudio
        self._settings.hotkey = str(self._hotkey_combo.currentData() or "Ctrl+Alt+Space")
        self._settings.port = int(self._port_spin.value())
        self._settings.always_on_top = self._top_chk.isChecked()

        existing = self._keystore.load_all()
        for vendor, (edit, clr) in self._key_inputs.items():
            if clr.isChecked():
                existing.pop(vendor, None)
            elif edit.text().strip():
                existing[vendor] = edit.text().strip()
        self._keystore.save_all(existing)
        self.accept()


class MainWindow(QtWidgets.QWidget):
    """Floating Windows 11 companion window for Freefall."""

    request_run_text = QtCore.Signal(str)
    request_mode_change = QtCore.Signal(str, object)  # mode, private_app
    request_clear_overlay = QtCore.Signal()
    request_stop_all = QtCore.Signal()
    request_ptt_start = QtCore.Signal()
    request_ptt_stop = QtCore.Signal()
    request_refresh_windows = QtCore.Signal()
    request_open_settings = QtCore.Signal()
    request_toggle_lang = QtCore.Signal()
    request_toggle_top = QtCore.Signal(bool)
    request_quit = QtCore.Signal()

    def __init__(self, settings: DesktopSettings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._mode = "dry-run"
        self._compact = settings.compact
        self._force_quit = False
        self.setMinimumWidth(460)
        self.resize(520, 440)
        self.setStyleSheet(APP_STYLESHEET)
        self._apply_topmost(settings.always_on_top)
        self._build_ui()
        self.retranslate()

    def _apply_topmost(self, on_top: bool) -> None:
        self.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, on_top)

    def set_topmost(self, on_top: bool) -> None:
        was_visible = self.isVisible()
        self._apply_topmost(on_top)
        if was_visible:
            self.show()

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(10)

        # Header
        hdr = QtWidgets.QHBoxLayout()
        self._title_lbl = QtWidgets.QLabel("Freefall")
        self._title_lbl.setStyleSheet("font-size: 15px; font-weight: 700; color: #f8fafc;")
        self._brain_pill = QtWidgets.QLabel("●")
        self._brain_pill.setStyleSheet(
            "padding: 2px 8px; border-radius: 10px; background: #1e293b; color: #fbbf24; font-size: 11px;"
        )
        self._session_pill = QtWidgets.QLabel("○")
        self._session_pill.setStyleSheet(
            "padding: 2px 8px; border-radius: 10px; background: #1e293b; color: #94a3b8; font-size: 11px;"
        )
        self._provider_lbl = QtWidgets.QLabel(self._settings.provider)
        self._provider_lbl.setStyleSheet("color: #94a3b8; font-size: 11px;")

        self._compact_btn = QtWidgets.QPushButton()
        self._pin_btn = QtWidgets.QPushButton()
        self._pin_btn.setCheckable(True)
        self._pin_btn.setChecked(self._settings.always_on_top)
        self._lang_btn = QtWidgets.QPushButton()
        self._settings_btn = QtWidgets.QPushButton()

        self._compact_btn.clicked.connect(self._toggle_compact)
        self._pin_btn.toggled.connect(lambda checked: self.request_toggle_top.emit(checked))
        self._lang_btn.clicked.connect(self.request_toggle_lang.emit)
        self._settings_btn.clicked.connect(self.request_open_settings.emit)

        hdr.addWidget(self._title_lbl)
        hdr.addWidget(self._brain_pill)
        hdr.addWidget(self._session_pill)
        hdr.addWidget(self._provider_lbl, 1)
        hdr.addWidget(self._compact_btn)
        hdr.addWidget(self._pin_btn)
        hdr.addWidget(self._lang_btn)
        hdr.addWidget(self._settings_btn)
        root.addLayout(hdr)

        # Mode pills
        mode_row = QtWidgets.QHBoxLayout()
        self._mode_group = QtWidgets.QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_btns: dict[str, QtWidgets.QPushButton] = {}
        for m in ("dry-run", "guide", "background", "drive"):
            btn = QtWidgets.QPushButton()
            btn.setObjectName("ModePill")
            btn.setProperty("mode", m)
            btn.setCheckable(True)
            btn.setChecked(m == self._mode)
            btn.clicked.connect(lambda _c=False, mode=m: self._on_mode_clicked(mode))
            self._mode_group.addButton(btn)
            self._mode_btns[m] = btn
            mode_row.addWidget(btn)
        root.addLayout(mode_row)

        self._mode_desc = QtWidgets.QLabel()
        self._mode_desc.setWordWrap(True)
        self._mode_desc.setStyleSheet("color: #94a3b8; font-size: 12px;")
        root.addWidget(self._mode_desc)

        # Scope / Private App row
        scope_row = QtWidgets.QHBoxLayout()
        self._scope_combo = QtWidgets.QComboBox()
        self._scope_combo.addItem("", "full")
        self._scope_combo.addItem("", "private")
        self._app_combo = QtWidgets.QComboBox()
        self._app_combo.setMinimumWidth(200)
        self._app_combo.setEnabled(False)
        self._refresh_btn = QtWidgets.QPushButton()

        self._scope_combo.currentIndexChanged.connect(self._on_scope_changed)
        self._app_combo.currentIndexChanged.connect(self._on_app_changed)
        self._refresh_btn.clicked.connect(self.request_refresh_windows.emit)

        scope_row.addWidget(self._scope_combo)
        scope_row.addWidget(self._app_combo, 1)
        scope_row.addWidget(self._refresh_btn)
        root.addLayout(scope_row)

        # Timeline + compact log controls
        self._timeline_wrap = QtWidgets.QWidget()
        tl_lay = QtWidgets.QVBoxLayout(self._timeline_wrap)
        tl_lay.setContentsMargins(0, 0, 0, 0)
        tl_lay.setSpacing(4)
        self._timeline = QtWidgets.QListWidget()
        self._timeline.setObjectName("Timeline")
        self._timeline.setWordWrap(True)
        tl_tools = QtWidgets.QHBoxLayout()
        tl_tools.addStretch(1)
        self._copy_log_btn = QtWidgets.QPushButton()
        self._copy_log_btn.setStyleSheet("padding: 2px 8px; font-size: 11px;")
        self._copy_log_btn.clicked.connect(self._copy_timeline)
        self._clear_log_btn = QtWidgets.QPushButton()
        self._clear_log_btn.setStyleSheet("padding: 2px 8px; font-size: 11px;")
        self._clear_log_btn.clicked.connect(self._timeline.clear)
        tl_tools.addWidget(self._copy_log_btn)
        tl_tools.addWidget(self._clear_log_btn)
        tl_lay.addWidget(self._timeline, 1)
        tl_lay.addLayout(tl_tools)
        self._timeline_wrap.setVisible(not self._compact)
        root.addWidget(self._timeline_wrap, 1)

        # Input row
        inp_row = QtWidgets.QHBoxLayout()
        self._input = QtWidgets.QLineEdit()
        self._input.returnPressed.connect(self._submit_text)
        self._run_btn = QtWidgets.QPushButton()
        self._run_btn.setObjectName("PrimaryBtn")
        self._run_btn.clicked.connect(self._submit_text)
        inp_row.addWidget(self._input, 1)
        inp_row.addWidget(self._run_btn)
        root.addLayout(inp_row)

        # Action row: PTT, Clear Overlay, STOP
        act_row = QtWidgets.QHBoxLayout()
        self._ptt_btn = QtWidgets.QPushButton()
        self._ptt_btn.setObjectName("PttBtn")
        self._ptt_btn.setProperty("recording", False)
        self._ptt_btn.pressed.connect(self.request_ptt_start.emit)
        self._ptt_btn.released.connect(self.request_ptt_stop.emit)

        self._clear_btn = QtWidgets.QPushButton()
        self._clear_btn.clicked.connect(self.request_clear_overlay.emit)

        self._stop_btn = QtWidgets.QPushButton()
        self._stop_btn.setObjectName("DangerBtn")
        self._stop_btn.clicked.connect(self.request_stop_all.emit)

        act_row.addWidget(self._ptt_btn, 1)
        act_row.addWidget(self._clear_btn)
        act_row.addWidget(self._stop_btn)
        root.addLayout(act_row)

    def retranslate(self) -> None:
        lang = self._settings.language
        self.setWindowTitle(tr(lang, "app_title"))
        self._compact_btn.setText(tr(lang, "expand_btn" if self._compact else "compact_btn"))
        self._pin_btn.setText(tr(lang, "pin_btn"))
        self._lang_btn.setText(tr(lang, "lang_btn"))
        self._settings_btn.setText(tr(lang, "settings_btn"))
        self._mode_btns["dry-run"].setText(tr(lang, "mode_dry_run"))
        self._mode_btns["guide"].setText(tr(lang, "mode_guide"))
        self._mode_btns["background"].setText(tr(lang, "mode_background"))
        self._mode_btns["drive"].setText(tr(lang, "mode_drive"))
        self._mode_desc.setText(tr(lang, f"mode_desc_{self._mode.replace('-', '_')}"))
        self._scope_combo.setItemText(0, tr(lang, "scope_full"))
        self._scope_combo.setItemText(1, tr(lang, "scope_private"))
        self._refresh_btn.setText(tr(lang, "refresh_windows"))
        self._input.setPlaceholderText(tr(lang, "input_placeholder"))
        self._run_btn.setText(tr(lang, "run_btn"))
        self._clear_btn.setText(tr(lang, "clear_overlay"))
        self._stop_btn.setText(tr(lang, "stop_btn"))
        self._copy_log_btn.setText(tr(lang, "copy_log"))
        self._clear_log_btn.setText(tr(lang, "clear_log"))
        self.set_recording(bool(self._ptt_btn.property("recording")))
        self._provider_lbl.setText(self._settings.provider)

    def set_session_status(self, state: str, detail: str = "") -> None:
        lang = self._settings.language
        colors = {
            "idle": "#94a3b8",
            "connecting": "#fbbf24",
            "active": "#34d399",
            "running": "#38bdf8",
            "stopped": "#f87171",
        }
        keys = {
            "idle": "session_idle",
            "connecting": "session_connecting",
            "active": "session_active",
            "running": "session_running",
            "stopped": "session_stopped",
        }
        self._session_pill.setText(f"○ {tr(lang, keys.get(state, 'session_idle'))}")
        self._session_pill.setStyleSheet(
            f"padding: 2px 8px; border-radius: 10px; background: #1e293b; color: {colors.get(state, '#94a3b8')}; font-size: 11px;"
        )
        if detail:
            self._session_pill.setToolTip(detail)

    def _copy_timeline(self) -> None:
        lines = [self._timeline.item(i).text() for i in range(self._timeline.count())]
        cb = QtWidgets.QApplication.clipboard()
        if cb is not None and lines:
            cb.setText("\n".join(lines))
            self.append_log(tr(self._settings.language, "log_copied"), "info")

    def set_brain_status(self, state: str, detail: str = "") -> None:
        lang = self._settings.language
        colors = {"starting": "#fbbf24", "ready": "#34d399", "error": "#f87171"}
        text_key = {"starting": "brain_starting", "ready": "brain_ready", "error": "brain_error"}.get(
            state, "brain_starting"
        )
        self._brain_pill.setText(f"● {tr(lang, text_key)}")
        self._brain_pill.setStyleSheet(
            f"padding: 2px 8px; border-radius: 10px; background: #1e293b; color: {colors.get(state, '#94a3b8')}; font-size: 11px;"
        )
        if detail:
            self._brain_pill.setToolTip(detail)

    def set_recording(self, active: bool) -> None:
        lang = self._settings.language
        self._ptt_btn.setProperty("recording", active)
        self._ptt_btn.style().unpolish(self._ptt_btn)
        self._ptt_btn.style().polish(self._ptt_btn)
        if active:
            self._ptt_btn.setText(tr(lang, "ptt_recording"))
        else:
            self._ptt_btn.setText(tr(lang, "ptt_hold", hotkey=self._settings.hotkey))

    def set_windows(self, windows: list[dict]) -> None:
        prev = self.selected_private_app()
        self._app_combo.blockSignals(True)
        self._app_combo.clear()
        if not windows:
            self._app_combo.addItem(tr(self._settings.language, "no_windows"), None)
        else:
            for w in windows:
                exe = str(w.get("exe") or "")
                title = str(w.get("title") or "")
                label = f"{exe} — {title[:42]}"
                self._app_combo.addItem(label, exe)
            if prev:
                idx = self._app_combo.findData(prev)
                if idx >= 0:
                    self._app_combo.setCurrentIndex(idx)
        self._app_combo.blockSignals(False)

    def selected_private_app(self) -> str | None:
        if self._scope_combo.currentData() != "private":
            return None
        val = self._app_combo.currentData()
        return str(val) if val else None

    def current_mode(self) -> str:
        return self._mode

    def set_mode_ui(self, mode: str) -> None:
        self._mode = mode
        if mode in self._mode_btns:
            self._mode_btns[mode].setChecked(True)
        self._mode_desc.setText(tr(self._settings.language, f"mode_desc_{mode.replace('-', '_')}"))

    def append_log(self, text: str, kind: str = "info") -> None:
        palette = {
            "info": "#cbd5e1",
            "say": "#7dd3fc",
            "ok": "#6ee7b7",
            "warn": "#fcd34d",
            "error": "#fca5a5",
            "user": "#c4b5fd",
        }
        item = QtWidgets.QListWidgetItem(text)
        item.setForeground(QtGui.QColor(palette.get(kind, "#cbd5e1")))
        self._timeline.addItem(item)
        while self._timeline.count() > 200:
            self._timeline.takeItem(0)
        self._timeline.scrollToBottom()

    def _toggle_compact(self) -> None:
        self._compact = not self._compact
        self._settings.compact = self._compact
        self._timeline_wrap.setVisible(not self._compact)
        self._compact_btn.setText(tr(self._settings.language, "expand_btn" if self._compact else "compact_btn"))
        self.resize(self.width(), 220 if self._compact else 440)

    def _on_mode_clicked(self, mode: str) -> None:
        if mode == "drive" and not self._settings.drive_consented:
            dlg = DriveConsentDialog(self._settings.language, self)
            if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                self.set_mode_ui(self._mode)
                return
            self._settings.drive_consented = True

        if mode == "background" and self._scope_combo.currentData() != "private":
            self._scope_combo.blockSignals(True)
            self._scope_combo.setCurrentIndex(1)
            self._app_combo.setEnabled(True)
            self._scope_combo.blockSignals(False)
            self.request_refresh_windows.emit()
            if not self.selected_private_app():
                self.append_log(tr(self._settings.language, "need_private_app"), "warn")
        self.set_mode_ui(mode)
        self.request_mode_change.emit(mode, self.selected_private_app())

    def _on_scope_changed(self) -> None:
        is_private = self._scope_combo.currentData() == "private"
        self._app_combo.setEnabled(is_private)
        if is_private:
            self.request_refresh_windows.emit()
        self.request_mode_change.emit(self._mode, self.selected_private_app())

    def _on_app_changed(self) -> None:
        if self._scope_combo.currentData() == "private":
            self.request_mode_change.emit(self._mode, self.selected_private_app())

    def _submit_text(self) -> None:
        txt = self._input.text().strip()
        if not txt:
            return
        self._input.clear()
        self.append_log(f"You: {txt}", "user")
        self.request_run_text.emit(txt)

    def prepare_quit(self) -> None:
        self._force_quit = True

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        if self._force_quit or not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            self.request_quit.emit()
            event.accept()
            return
        event.ignore()
        self.hide()
