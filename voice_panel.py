#!/usr/bin/env python3
"""
Pestaña «Voz» del asistente: ajustes de transcripción y manos libres.

El micrófono no está aquí sino en la barra de entrada del chat (voice_chat.py):
lo que se dice y lo que responde el asistente aparecen escritos en la misma
conversación. El navegador no habla: solo reconoce la voz del usuario.
"""
from __future__ import annotations

from voice_control_i18n import tr
from PySide6.QtCore import Qt, QSettings, QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QScrollArea, QVBoxLayout, QWidget)

from base_panel import BasePanel
from voice_audio import VoiceRecorder, test_transcription_server

SETTINGS_ORG = "Katphi"
SETTINGS_APP = "VoiceControl"
DEFAULTS = {
    "stt_url": "http://localhost:8000/v1",
    "stt_model": "Systran/faster-whisper-small",
    "stt_key": "",
    "language": "es",
    "input_device": "",
    "handsfree": False,
    "wake_word": "Katphi",
}


def set_setting(key, value) -> None:
    QSettings(SETTINGS_ORG, SETTINGS_APP).setValue(key, value)


def get_setting(key):
    """Valor guardado de un ajuste del control por voz (con su tipo por defecto)."""
    default = DEFAULTS[key]
    value = QSettings(SETTINGS_ORG, SETTINGS_APP).value(key, default)
    if isinstance(default, bool):
        return value in (True, "true", "1", 1)
    return value


class _ServerTestWorker(QThread):
    """Comprueba el servidor de transcripción fuera del hilo de la interfaz."""
    result = Signal(bool, str)

    def __init__(self, url: str, api_key: str, parent=None):
        super().__init__(parent)
        self._url = url
        self._api_key = api_key

    def run(self):
        ok, msg = test_transcription_server(self._url, self._api_key)
        self.result.emit(ok, msg)


class VoicePanel(BasePanel):
    """Ajustes del control por voz, como una pestaña más del asistente."""

    settings_saved = Signal()

    def __init__(self, parent=None):
        self._threads = []                # workers vivos: no se destruyen hasta que terminan
        super().__init__(parent)

    # ── BasePanel ──

    def setup_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)

        layout = QVBoxLayout(body)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        intro = QLabel(tr("Pulsa el micrófono junto al botón de enviar, o Ctrl+Shift+Espacio "
                          "desde cualquier sitio, y habla. Lo que digas y la respuesta aparecen "
                          "en el chat."))
        intro.setWordWrap(True)
        intro.setObjectName("voiceHint")
        layout.addWidget(intro)

        hint = QLabel(tr("Prueba: «busca recetas de lentejas», «abre el segundo», «resume esta "
                         "página», «vuelve atrás», «cierra la pestaña», «baja», «pestaña 2»."))
        hint.setWordWrap(True)
        hint.setObjectName("voiceHint")
        layout.addWidget(hint)

        layout.addWidget(self._section(tr("Manos libres")))
        self.handsfree_check = QCheckBox(tr("Escuchar siempre y atender a la palabra de activación"))
        self.handsfree_check.setChecked(get_setting("handsfree"))
        layout.addWidget(self.handsfree_check)
        form0 = QFormLayout()
        self.wake_input = QLineEdit(get_setting("wake_word"))
        self.wake_input.setPlaceholderText(DEFAULTS["wake_word"])
        form0.addRow(tr("Palabra de activación"), self.wake_input)
        layout.addLayout(form0)
        hf_hint = QLabel(tr("Di «Katphi» y tu orden («Katphi, baja»), o solo «Katphi» y espera el "
                            "tono. Tras cada respuesta puedes seguir hablando unos segundos sin "
                            "repetirla. «Deja de escuchar» lo desactiva. Con manos libres el micrófono está siempre abierto y "
                            "todo lo que se oye se envía al servidor de transcripción: usa uno local."))
        hf_hint.setWordWrap(True)
        hf_hint.setObjectName("voiceHint")
        layout.addWidget(hf_hint)

        layout.addWidget(self._section(tr("Transcripción (servidor local)")))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        self.url_input = QLineEdit(get_setting("stt_url"))
        self.url_input.setPlaceholderText(DEFAULTS["stt_url"])
        self.url_input.setToolTip(tr("Servidor compatible con /v1/audio/transcriptions "
                                     "(speaches, whisper.cpp server, LocalAI...)"))
        form.addRow(tr("URL"), self.url_input)
        self.model_input = QLineEdit(get_setting("stt_model"))
        form.addRow(tr("Modelo"), self.model_input)
        self.key_input = QLineEdit(get_setting("stt_key"))
        self.key_input.setEchoMode(QLineEdit.Password)
        self.key_input.setPlaceholderText(tr("Opcional"))
        form.addRow(tr("API key"), self.key_input)
        self.lang_input = QComboBox()
        for code, name in (("es", tr("Español")), ("en", tr("Inglés")), ("", tr("Detectar"))):
            self.lang_input.addItem(name, code)
        self.lang_input.setCurrentIndex(max(0, self.lang_input.findData(get_setting("language"))))
        form.addRow(tr("Idioma"), self.lang_input)
        self.device_input = QComboBox()
        self.device_input.addItem(tr("Predeterminado"), "")
        for d in VoiceRecorder.input_devices():
            self.device_input.addItem(d.description(), bytes(d.id()).hex())
        self.device_input.setCurrentIndex(max(0, self.device_input.findData(get_setting("input_device"))))
        form.addRow(tr("Micrófono"), self.device_input)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.addWidget(self.create_icon_button("ide_save", tr("Guardar ajustes"), self._save_settings))
        buttons.addWidget(self.create_icon_button("diagnostics", tr("Probar el servidor de transcripción"),
                                                  self._test_server))
        buttons.addStretch()
        layout.addLayout(buttons)
        self.settings_status = QLabel("")
        self.settings_status.setWordWrap(True)
        layout.addWidget(self.settings_status)
        layout.addStretch()

    def _apply_base_theme(self):
        super()._apply_base_theme()
        c = self.get_theme_colors()
        self.setStyleSheet(self.styleSheet() + f"""
            QLabel {{ background: transparent; }}
            QLabel#voiceSection {{ font-size: 10px; font-weight: 600; letter-spacing: 0.8px;
                                   color: {c['text_secondary']}; padding-top: 6px; }}
            QLabel#voiceHint {{ font-size: 11px; color: {c['text_secondary']}; }}
            QLabel[level="busy"] {{ color: {c['accent']}; }}
            QLabel[level="ok"] {{ color: {c['success']}; }}
            QLabel[level="error"] {{ color: {c['error']}; }}
        """)

    def _section(self, text: str) -> QLabel:
        label = QLabel(text.upper())
        label.setObjectName("voiceSection")
        return label

    # ── ajustes ──

    def _save_settings(self):
        s = QSettings(SETTINGS_ORG, SETTINGS_APP)
        s.setValue("stt_url", self.url_input.text().strip() or DEFAULTS["stt_url"])
        s.setValue("stt_model", self.model_input.text().strip())
        s.setValue("stt_key", self.key_input.text().strip())
        s.setValue("language", self.lang_input.currentData())
        s.setValue("input_device", self.device_input.currentData())
        s.setValue("handsfree", self.handsfree_check.isChecked())
        s.setValue("wake_word", self.wake_input.text().strip() or DEFAULTS["wake_word"])
        self._show_settings_status(tr("Ajustes guardados."), "ok")
        self.settings_saved.emit()

    def set_handsfree(self, enabled: bool) -> None:
        """Refleja un cambio hecho por voz o desde el micrófono (ya guardado)."""
        self.handsfree_check.setChecked(enabled)

    def _test_server(self):
        self._show_settings_status(tr("Comprobando..."), "busy")
        worker = _ServerTestWorker(self.url_input.text().strip() or DEFAULTS["stt_url"],
                                   self.key_input.text().strip(), self)
        worker.result.connect(lambda ok, msg: self._show_settings_status(msg, "ok" if ok else "error"))
        self._threads.append(worker)

        def _done(w=worker):
            if w in self._threads:
                self._threads.remove(w)
            w.deleteLater()
        worker.finished.connect(_done)
        worker.start()

    def _show_settings_status(self, text: str, level: str):
        self.settings_status.setText(text)
        self.settings_status.setProperty("level", level)
        self.settings_status.style().unpolish(self.settings_status)
        self.settings_status.style().polish(self.settings_status)

    def cleanup(self):
        for w in list(self._threads):
            try:
                w.result.disconnect()
            except (RuntimeError, TypeError):
                pass
            w.wait(3000)
