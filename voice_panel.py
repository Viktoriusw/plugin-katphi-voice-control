#!/usr/bin/env python3
"""
Panel del control por voz: micrófono, estado, lo que se ha entendido, la
respuesta del asistente y los ajustes de transcripción y voz.

El texto reconocido se envía al asistente de navegación (ChatPanelSafe) con
submit_message(), así que la voz puede hacer todo lo que hace el chat:
órdenes directas, búsquedas, abrir resultados, resúmenes y acciones del LLM.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QSettings, QThread, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QProgressBar, QPushButton, QSlider, QVBoxLayout,
                               QWidget)

from base_panel import BasePanel
from voice_audio import (TTS_AVAILABLE, Speaker, TranscribeWorker, VoiceRecorder,
                         test_transcription_server)

SETTINGS_ORG = "Katphi"
SETTINGS_APP = "VoiceControl"
DEFAULTS = {
    "stt_url": "http://localhost:8000/v1",
    "stt_model": "Systran/faster-whisper-small",
    "stt_key": "",
    "language": "es",
    "speak_replies": True,
    "voice": "",
    "rate": 0,          # -10..10 (slider) -> -1..1
    "input_device": "",
}

# Estados del panel: texto y nivel (para el color)
STATES = {
    "idle": ("Pulsa el micrófono o Ctrl+Shift+Espacio y habla", ""),
    "listening": ("Escuchando...", "busy"),
    "transcribing": ("Transcribiendo...", "busy"),
    "thinking": ("El asistente está trabajando...", "busy"),
    "speaking": ("Respondiendo...", "ok"),
}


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

    def __init__(self, main_window, parent=None):
        self._main = main_window
        self._settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        self._worker = None
        self._threads = []           # workers vivos: no se destruyen hasta que terminan
        self._chat = None
        self._voice_turn = False     # el turno actual del asistente lo empezó la voz
        self._spoken_this_turn = False
        super().__init__(parent)

        self.recorder = VoiceRecorder(self)
        self.recorder.level_changed.connect(lambda v: self.level_bar.setValue(int(v * 100)))
        self.recorder.finished.connect(self._on_recorded)
        self.recorder.cancelled.connect(self._on_record_cancelled)
        self.recorder.failed.connect(self._on_error)

        self.speaker = Speaker(self)
        self.speaker.speaking_changed.connect(
            lambda speaking: self._set_state("speaking" if speaking else "idle"))
        self._apply_tts_settings()

        self._chat = None
        QTimer.singleShot(0, self._connect_assistant)

    # ── BasePanel ──

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        title = QLabel("CONTROL POR VOZ")
        title.setStyleSheet("font-size: 11px; font-weight: 600; letter-spacing: 0.8px; "
                            "background: transparent;")
        layout.addWidget(title)

        # Micrófono + estado
        mic_row = QHBoxLayout()
        self.mic_btn = self.create_icon_button("mic", "Hablar (Ctrl+Shift+Espacio)",
                                               self.toggle_listening, size=52, icon_size=24)
        mic_row.addWidget(self.mic_btn)
        state_col = QVBoxLayout()
        self.state_label = QLabel()
        self.state_label.setWordWrap(True)
        state_col.addWidget(self.state_label)
        self.level_bar = QProgressBar()
        self.level_bar.setRange(0, 100)
        self.level_bar.setTextVisible(False)
        self.level_bar.setFixedHeight(4)
        state_col.addWidget(self.level_bar)
        mic_row.addLayout(state_col, 1)
        layout.addLayout(mic_row)

        layout.addWidget(self._section("Has dicho"))
        self.heard_label = QLabel("—")
        self.heard_label.setWordWrap(True)
        self.heard_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.heard_label)

        layout.addWidget(self._section("Respuesta"))
        self.reply_label = QLabel("—")
        self.reply_label.setWordWrap(True)
        self.reply_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.reply_label)

        hint = QLabel("Prueba: «busca recetas de lentejas», «abre el segundo», «resume esta "
                      "página», «vuelve atrás», «cierra la pestaña», «baja», «pestaña 2».")
        hint.setWordWrap(True)
        hint.setObjectName("voiceHint")
        layout.addWidget(hint)

        layout.addWidget(self._section("Transcripción (servidor local)"))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        self.url_input = QLineEdit(self._get("stt_url"))
        self.url_input.setPlaceholderText(DEFAULTS["stt_url"])
        self.url_input.setToolTip("Servidor compatible con /v1/audio/transcriptions "
                                  "(speaches, whisper.cpp server, LocalAI...)")
        form.addRow("URL", self.url_input)
        self.model_input = QLineEdit(self._get("stt_model"))
        form.addRow("Modelo", self.model_input)
        self.key_input = QLineEdit(self._get("stt_key"))
        self.key_input.setEchoMode(QLineEdit.Password)
        self.key_input.setPlaceholderText("Opcional")
        form.addRow("API key", self.key_input)
        self.lang_input = QComboBox()
        for code, name in (("es", "Español"), ("en", "English"), ("", "Detectar")):
            self.lang_input.addItem(name, code)
        self.lang_input.setCurrentIndex(max(0, self.lang_input.findData(self._get("language"))))
        form.addRow("Idioma", self.lang_input)
        self.device_input = QComboBox()
        self.device_input.addItem("Predeterminado", "")
        for d in VoiceRecorder.input_devices():
            self.device_input.addItem(d.description(), bytes(d.id()).hex())
        self.device_input.setCurrentIndex(max(0, self.device_input.findData(self._get("input_device"))))
        form.addRow("Micrófono", self.device_input)
        layout.addLayout(form)

        layout.addWidget(self._section("Voz de respuesta"))
        form2 = QFormLayout()
        self.speak_check = QCheckBox("Leer las respuestas en voz alta")
        self.speak_check.setChecked(self._get("speak_replies"))
        form2.addRow(self.speak_check)
        self.voice_input = QComboBox()
        self.voice_input.addItem("Predeterminada", "")
        self.rate_slider = QSlider(Qt.Horizontal)
        self.rate_slider.setRange(-10, 10)
        self.rate_slider.setValue(int(self._get("rate")))
        form2.addRow("Voz", self.voice_input)
        form2.addRow("Velocidad", self.rate_slider)
        layout.addLayout(form2)
        if not TTS_AVAILABLE:
            self.speak_check.setChecked(False)
            self.speak_check.setEnabled(False)
            self.speak_check.setToolTip("Esta versión del navegador no incluye síntesis de voz.")

        buttons = QHBoxLayout()
        buttons.addWidget(self.create_icon_button("ide_save", "Guardar ajustes", self._save_settings))
        buttons.addWidget(self.create_icon_button("diagnostics", "Probar el servidor de transcripción",
                                                  self._test_server))
        buttons.addStretch()
        layout.addLayout(buttons)
        self.settings_status = QLabel("")
        self.settings_status.setWordWrap(True)
        layout.addWidget(self.settings_status)
        layout.addStretch()

        self._set_state("idle")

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
            QProgressBar {{ background: {c['surface_1']}; border: none; border-radius: 2px; }}
            QProgressBar::chunk {{ background: {c['accent']}; border-radius: 2px; }}
            QPushButton#katphiIconBtn[listening="true"] {{
                border: 2px solid {c['error']}; background: {c['error_subtle']};
            }}
        """)

    def _section(self, text: str) -> QLabel:
        label = QLabel(text.upper())
        label.setObjectName("voiceSection")
        return label

    def _set_level(self, widget, level: str):
        widget.setProperty("level", level)
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _set_state(self, state: str, text: str = ""):
        default_text, level = STATES.get(state, ("", ""))
        self.state_label.setText(text or default_text)
        self._set_level(self.state_label, level)
        listening = state == "listening"
        self.mic_btn.setProperty("listening", "true" if listening else "false")
        self.mic_btn.setProperty("icon_name", "mic-off" if listening else "mic")
        self._refresh_icon_button(self.mic_btn)
        self.mic_btn.style().unpolish(self.mic_btn)
        self.mic_btn.style().polish(self.mic_btn)
        if not listening:
            self.level_bar.setValue(0)

    # ── ajustes ──

    def _get(self, key):
        default = DEFAULTS[key]
        value = self._settings.value(key, default)
        if isinstance(default, bool):
            return value in (True, "true", "1", 1)
        return value

    def _save_settings(self):
        self._settings.setValue("stt_url", self.url_input.text().strip() or DEFAULTS["stt_url"])
        self._settings.setValue("stt_model", self.model_input.text().strip())
        self._settings.setValue("stt_key", self.key_input.text().strip())
        self._settings.setValue("language", self.lang_input.currentData())
        self._settings.setValue("input_device", self.device_input.currentData())
        self._settings.setValue("speak_replies", self.speak_check.isChecked())
        self._settings.setValue("voice", self.voice_input.currentData())
        self._settings.setValue("rate", self.rate_slider.value())
        self._apply_tts_settings()
        self._show_settings_status("Ajustes guardados.", "ok")

    def _apply_tts_settings(self):
        if not self.speaker.available:
            return
        current = self._get("voice")
        if self.voice_input.count() <= 1:
            for v in self.speaker.voices():
                self.voice_input.addItem(v.name(), v.name())
        self.voice_input.setCurrentIndex(max(0, self.voice_input.findData(current)))
        self.speaker.configure(self._get("language") or "es", current, int(self._get("rate")) / 10)

    def _test_server(self):
        self._show_settings_status("Comprobando...", "busy")
        worker = _ServerTestWorker(self.url_input.text().strip() or DEFAULTS["stt_url"],
                                   self.key_input.text().strip(), self)
        worker.result.connect(lambda ok, msg: self._show_settings_status(msg, "ok" if ok else "error"))
        self._track(worker)
        worker.start()

    def _track(self, worker: QThread):
        """Mantiene la referencia hasta que el hilo termina (evita destruir un QThread vivo)."""
        self._threads.append(worker)

        def _done(w=worker):
            if w in self._threads:
                self._threads.remove(w)
            w.deleteLater()
        worker.finished.connect(_done)

    def _show_settings_status(self, text: str, level: str):
        self.settings_status.setText(text)
        self._set_level(self.settings_status, level)

    # ── asistente ──

    def _connect_assistant(self):
        chat = getattr(self._main, "chat_panel", None)
        if chat is None or not hasattr(chat, "submit_message"):
            self.mic_btn.setEnabled(False)
            self._set_state("idle", "El control por voz necesita Katphi 3.5.3 o superior "
                                    "con el asistente activado.")
            self._set_level(self.state_label, "error")
            return
        self._chat = chat
        chat.reply_finished.connect(self._on_reply)
        chat.notice.connect(self._on_notice)
        chat.busy_changed.connect(self._on_busy_changed)

    def _on_reply(self, text: str):
        if not self._voice_turn:
            return
        self._voice_turn = False
        if text:
            self.reply_label.setText(text)
            self._speak(text)
        elif not self._spoken_this_turn:
            self._set_state("idle")

    def _on_notice(self, text: str):
        if not self._voice_turn:
            return
        self.reply_label.setText(text)
        self._speak(text)

    def _on_busy_changed(self, busy: bool):
        if not self._voice_turn:
            return
        if busy:
            self._set_state("thinking")
        else:
            # reply_finished llega justo después en la misma llamada: esperar a la
            # siguiente vuelta del bucle antes de dar el turno por terminado
            QTimer.singleShot(0, self._end_turn_if_idle)

    def _end_turn_if_idle(self):
        if self._voice_turn and self._chat is not None and not self._chat.is_busy():
            self._voice_turn = False
            if not self._spoken_this_turn:
                self._set_state("idle")

    def _speak(self, text: str):
        self._spoken_this_turn = True
        if self.speak_check.isChecked() and self.speaker.available:
            self.speaker.say(text)
        else:
            self._set_state("idle")

    # ── grabación ──

    def toggle_listening(self):
        if self.recorder.is_recording():
            self.recorder.stop()
            return
        if self._chat is None:
            self._connect_assistant()
            if self._chat is None:
                return
        self.speaker.stop()  # hablar interrumpe la lectura
        device = self._get("input_device")
        self.recorder.start(bytes.fromhex(device) if device else b"")
        if self.recorder.is_recording():
            self._set_state("listening")

    def _on_recorded(self, wav: bytes):
        self._set_state("transcribing")
        self._worker = TranscribeWorker(
            wav, self._get("stt_url"), self._get("stt_model"), self._get("language"),
            self._get("stt_key"), self)
        self._worker.done.connect(self._on_transcribed)
        self._worker.failed.connect(self._on_error)
        self._track(self._worker)
        self._worker.start()

    def _on_record_cancelled(self, reason: str):
        self._set_state("idle", reason)

    def _on_transcribed(self, text: str):
        if not text:
            self._set_state("idle", "No he entendido nada. Inténtalo de nuevo.")
            return
        self.heard_label.setText(text)
        self.reply_label.setText("—")
        self._voice_turn = True
        self._spoken_this_turn = False
        self._set_state("thinking")
        self._chat.submit_message(text, source="voice")
        # Órdenes directas se resuelven dentro de submit_message
        QTimer.singleShot(0, self._end_turn_if_idle)

    def _on_error(self, message: str):
        self._set_state("idle", message)
        self._set_level(self.state_label, "error")

    def cleanup(self):
        self.recorder.cancel()
        self.speaker.stop()
        chat = self._chat
        if chat is not None:
            for sig, slot in ((chat.reply_finished, self._on_reply),
                              (chat.notice, self._on_notice),
                              (chat.busy_changed, self._on_busy_changed)):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            self._chat = None
        # Esperar a los hilos en curso (transcripción, prueba del servidor)
        # para no destruir un QThread vivo al cerrar o desinstalar
        for w in list(self._threads):
            for sig in ("done", "failed", "result"):
                try:
                    getattr(w, sig).disconnect()
                except (AttributeError, RuntimeError, TypeError):
                    pass
            w.wait(3000)
