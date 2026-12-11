#!/usr/bin/env python3
"""
Control por voz integrado en el asistente de IA.

Pone un botón de micrófono junto al botón de enviar del chat (ChatPanelSafe) y una
pestaña «Voz» con los ajustes. Lo que se dice se transcribe y se envía al asistente
con submit_message(), así que aparece en la conversación como un mensaje más, y
la respuesta llega escrita en el chat (el navegador no habla: solo reconoce la voz
del usuario). El estado (escuchando, transcribiendo...) se
muestra en el propio campo de texto del chat.

Manos libres: el micrófono queda abierto y solo se atiende lo que empieza por la
palabra de activación («Katphi, baja»). Tras cada respuesta hay unos segundos en
los que se puede seguir hablando sin repetirla. Unos tonos cortos indican cuándo
escucha.

El plugin no modifica el núcleo: localiza los widgets del chat y los añade a su
interfaz, y los quita al desactivarse.
"""
from __future__ import annotations

import time

from voice_control_i18n import tr
from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QMenu, QProgressBar, QPushButton

from voice_audio import Earcons, TranscribeWorker, VoiceRecorder
from voice_panel import VoicePanel, get_setting, set_setting
from voice_wake import (dictated_symbols, is_hallucination, parse_voice_command, split_wake,
                        transcription_prompt)

SHORTCUT_TEXT = "Ctrl+Shift+Espacio"

# Texto del campo del chat en cada estado (None = el texto original del chat)
STATE_TEXT = {
    "idle": None,
    "standby": "Manos libres: di «{wake}» y tu orden",
    "listening": "Te escucho... (habla, o pulsa el micrófono para terminar)",
    "transcribing": "Transcribiendo...",
    "thinking": None,
}


class VoiceChatController(QObject):
    """Une el micrófono y la transcripción con el chat."""

    ATTACH_RETRY_MS = 1500
    COMMAND_WINDOW_MS = 8000     # tras decir solo «Katphi», tiempo para dar la orden
    FOLLOWUP_MS = 6000           # tras una respuesta, se puede seguir sin la palabra
    RESUME_DELAY_MS = 400        # pausa antes de volver a abrir el micrófono

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self._main = main_window
        self._chat = None
        self.mic_btn = None
        self.level_bar = None
        self.settings_panel = None
        self._placeholder = ""
        self._theme_engine = None
        self._state = "idle"
        self._worker = None
        self._threads = []           # workers vivos: no se destruyen hasta que terminan
        self._voice_turn = False     # el turno actual del asistente lo empezó la voz

        # Manos libres
        self._handsfree = bool(get_setting("handsfree"))
        self._handsfree_paused = False   # tras un error, hasta que vuelva a funcionar
        self._capture = ""               # "manual" | "standby": para qué es la grabación en curso
        self._command_until = 0.0        # hasta cuándo no hace falta la palabra de activación
        self._speech_at = 0.0            # cuándo empezó a hablar en la grabación en curso
        self._as_command = False         # la grabación transcrita es una orden (sin palabra)
        self._quiet_cancel = False       # cancelar sin avisar (cambio de modo)
        self._followup_pending = False   # al acabar la respuesta, abrir la ventana de seguimiento

        self.recorder = VoiceRecorder(self)
        self.recorder.level_changed.connect(self._on_level)
        self.recorder.speech_started.connect(self._on_speech_started)
        self.recorder.finished.connect(self._on_recorded)
        self.recorder.cancelled.connect(self._on_record_cancelled)
        self.recorder.failed.connect(self._on_record_failed)

        self.earcons = Earcons(self)

        # El chat puede no existir aún (se crea bajo demanda): reintentar hasta tenerlo
        self._attach_timer = QTimer(self)
        self._attach_timer.setInterval(self.ATTACH_RETRY_MS)
        self._attach_timer.timeout.connect(self.attach)

        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.timeout.connect(self._resume_standby)

        # Fin de la ventana para dar la orden sin la palabra de activación
        self._window_timer = QTimer(self)
        self._window_timer.setSingleShot(True)
        self._window_timer.timeout.connect(self._on_command_window_closed)

        self._start_timer = QTimer(self)   # abrir el micro cuando acaba el tono
        self._start_timer.setSingleShot(True)
        self._start_timer.timeout.connect(self._start_pending_capture)
        self._pending_capture = ""

    # ── integración con el chat ──

    @property
    def attached(self) -> bool:
        return self._chat is not None

    @property
    def handsfree(self) -> bool:
        return self._handsfree

    def start(self) -> None:
        if self.attach():
            self._schedule_resume()
        else:
            self._attach_timer.start()

    def attach(self) -> bool:
        """Añade el micrófono y la pestaña «Voz» al chat. True si ya está integrado."""
        if self._chat is not None:
            return True
        chat = getattr(self._main, "chat_panel", None)
        send_btn = getattr(chat, "send_btn", None)
        if chat is None or send_btn is None or not hasattr(chat, "submit_message"):
            return False
        input_row, input_area = self._find_input_row(send_btn)
        if input_row is None:
            return False

        self._chat = chat
        self._attach_timer.stop()

        # Micrófono, justo antes del botón de enviar
        self.mic_btn = QPushButton()
        self.mic_btn.setObjectName("chatVoice")
        self.mic_btn.setFixedSize(28, 28)
        self.mic_btn.setAccessibleName(tr("Hablar con el asistente"))
        self.mic_btn.clicked.connect(self.toggle_listening)
        self.mic_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.mic_btn.customContextMenuRequested.connect(self._show_mic_menu)
        input_row.insertWidget(input_row.indexOf(send_btn), self.mic_btn)

        # Nivel del micrófono bajo el campo de texto, solo mientras se escucha
        self.level_bar = QProgressBar()
        self.level_bar.setRange(0, 100)
        self.level_bar.setTextVisible(False)
        self.level_bar.setFixedHeight(3)
        self.level_bar.hide()
        if input_area is not None:
            input_area.insertWidget(input_area.indexOf(input_row) + 1, self.level_bar)

        # Ajustes como una pestaña más del asistente
        tabs = getattr(chat, "tab_widget", None)
        if tabs is not None:
            self.settings_panel = VoicePanel()
            self.settings_panel.settings_saved.connect(self._on_settings_saved)
            help_idx = tabs.count() - 1 if tabs.count() > 1 else tabs.count()
            tabs.insertTab(help_idx, self.settings_panel, tr("Voz"))

        self._placeholder = chat.message_input.placeholderText()
        chat.reply_finished.connect(self._on_reply)
        chat.busy_changed.connect(self._on_busy_changed)
        self._theme_engine = self._connect_theme()
        self._set_state(self._state)
        if self._handsfree:
            self._schedule_resume()
        return True

    @staticmethod
    def _find_input_row(send_btn):
        """Layout horizontal que contiene el botón de enviar y el layout que lo contiene."""
        area = send_btn.parentWidget()
        outer = area.layout() if area is not None else None
        if outer is None:
            return None, None
        if outer.indexOf(send_btn) >= 0:
            return outer, None
        for i in range(outer.count()):
            row = outer.itemAt(i).layout()
            if row is not None and row.indexOf(send_btn) >= 0:
                return row, outer
        return None, None

    def detach(self) -> None:
        """Quita del chat todo lo que añadió el plugin."""
        self._attach_timer.stop()
        chat, self._chat = self._chat, None
        if chat is None:
            return
        for sig, slot in ((chat.reply_finished, self._on_reply),
                          (chat.busy_changed, self._on_busy_changed)):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        if self._theme_engine is not None:
            try:
                self._theme_engine.theme_changed.disconnect(self._style_mic)
            except (RuntimeError, TypeError):
                pass
        try:
            chat.message_input.setPlaceholderText(self._placeholder)
        except RuntimeError:
            pass
        if self.settings_panel is not None:
            tabs = getattr(chat, "tab_widget", None)
            if tabs is not None and tabs.indexOf(self.settings_panel) >= 0:
                tabs.removeTab(tabs.indexOf(self.settings_panel))
            self.settings_panel.cleanup()
            self.settings_panel.deleteLater()
            self.settings_panel = None
        for w in (self.mic_btn, self.level_bar):
            if w is not None:
                w.hide()
                w.deleteLater()
        self.mic_btn = self.level_bar = None

    def show_chat(self) -> None:
        """Muestra la conversación del asistente (para el atajo de teclado)."""
        main, chat = self._main, self._chat
        stack = getattr(main, "advanced_panel_stack", None)
        if chat is None or stack is None or not hasattr(main, "show_advanced_panel"):
            return
        if stack.currentWidget() is not chat or not stack.isVisible():
            main.show_advanced_panel(chat)
        tabs = getattr(chat, "tab_widget", None)
        if tabs is not None:
            tabs.setCurrentIndex(0)

    def _show_mic_menu(self, pos) -> None:
        menu = QMenu(self.mic_btn)
        action = menu.addAction(tr("Manos libres (di «{wake}»)", wake=self._wake_word()))
        action.setCheckable(True)
        action.setChecked(self._handsfree)
        action.toggled.connect(lambda on: self.set_handsfree(on, announce=False))
        settings = menu.addAction(tr("Ajustes de voz"))
        settings.triggered.connect(self._open_settings)
        menu.exec(self.mic_btn.mapToGlobal(pos))

    def _open_settings(self) -> None:
        tabs = getattr(self._chat, "tab_widget", None)
        if tabs is not None and self.settings_panel is not None:
            tabs.setCurrentWidget(self.settings_panel)

    # ── apariencia ──

    def _connect_theme(self):
        try:
            from ui.core.theme_engine import get_theme_engine
            engine = get_theme_engine()
        except ImportError:
            return None
        if engine is not None:
            engine.theme_changed.connect(self._style_mic)
        return engine

    def _style_mic(self, *_):
        btn, chat = self.mic_btn, self._chat
        if btn is None or chat is None:
            return
        c = chat.get_theme_colors()
        listening = self._state == "listening"
        standby = self._state == "standby"
        border = c["error"] if listening else c["accent"] if standby else c["border"]
        bg = c.get("error_subtle", "transparent") if listening else "transparent"
        btn.setStyleSheet(f"""
            QPushButton#chatVoice {{
                background: {bg}; border: 1px solid {border}; border-radius: 6px;
            }}
            QPushButton#chatVoice:hover {{ border-color: {c['accent']}; }}
            QPushButton#chatVoice:disabled {{ border-color: {c['border']}; }}
        """)
        if self.level_bar is not None:
            self.level_bar.setStyleSheet(
                f"QProgressBar {{ background: transparent; border: none; }}"
                f"QProgressBar::chunk {{ background: {c['accent']}; border-radius: 1px; }}")
        icon_name = "mic-off" if listening else "mic"
        color = c["error"] if listening else c["accent"] if standby else c["text_secondary"]
        try:
            from base_panel import build_strip_icon, resolve_icon_path
            from PySide6.QtCore import QSize
            path = resolve_icon_path(icon_name)
            if path:
                btn.setIcon(build_strip_icon(path, color, QSize(16, 16)))
                btn.setIconSize(QSize(16, 16))
                return
        except ImportError:
            pass
        btn.setText("●" if listening else "🎤")

    def _set_state(self, state: str, message: str = "") -> None:
        self._state = state
        chat = self._chat
        if chat is None:
            return
        if message:
            text = message
        elif STATE_TEXT.get(state):
            text = tr(STATE_TEXT[state], wake=self._wake_word())
        else:
            text = self._placeholder
        chat.message_input.setPlaceholderText(text)
        if self.level_bar is not None:
            self.level_bar.setVisible(state == "listening")
            if state != "listening":
                self.level_bar.setValue(0)
        if self.mic_btn is not None:
            if state == "listening":
                tip = tr("Terminar de hablar")
            elif state == "standby":
                tip = tr("Manos libres activo: di «{wake}» o pulsa para hablar ya. "
                         "Clic derecho para desactivarlo.", wake=self._wake_word())
            else:
                tip = tr("Hablar ({shortcut}). Clic derecho: manos libres y ajustes.",
                         shortcut=SHORTCUT_TEXT)
            self.mic_btn.setToolTip(tip)
        self._style_mic()
        if state == "idle":
            if self._followup_pending and self._handsfree:
                # Conversación: tras la respuesta se puede seguir sin repetir la palabra
                self._followup_pending = False
                self._open_command_window(self.FOLLOWUP_MS)
            self._schedule_resume()

    def _on_level(self, value: float) -> None:
        if self.level_bar is not None:
            self.level_bar.setValue(int(value * 100))

    # ── ajustes ──

    def _on_settings_saved(self) -> None:
        enabled = bool(get_setting("handsfree"))
        if enabled != self._handsfree:
            self.set_handsfree(enabled, announce=False)
        elif self._state == "standby":
            self._set_state("standby")   # la palabra de activación puede haber cambiado

    def _flash(self, text: str) -> None:
        """Aviso breve en el campo del chat (el navegador no habla)."""
        self._set_state("idle", text)
        QTimer.singleShot(3000, self._restore_placeholder_if_idle)

    # ── asistente ──

    def _on_reply(self, text: str):
        if not self._voice_turn:
            return
        self._voice_turn = False
        self._set_state("idle")    # la respuesta ya está escrita en el chat

    def _on_busy_changed(self, busy: bool):
        if not self._voice_turn:
            if not busy and self._state == "idle":
                self._schedule_resume()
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
            self._set_state("idle")

    # ── manos libres ──

    def _wake_word(self) -> str:
        return (get_setting("wake_word") or "Katphi").strip() or "Katphi"

    def set_handsfree(self, enabled: bool, announce: bool = True) -> None:
        """Activa o desactiva manos libres (y lo guarda)."""
        self._handsfree = enabled
        self._handsfree_paused = False
        set_setting("handsfree", enabled)
        if self.settings_panel is not None:
            self.settings_panel.set_handsfree(enabled)
        if enabled:
            if announce:
                self.earcons.play("done")
                self._flash(tr("Manos libres activado. Di {wake} y tu orden.", wake=self._wake_word()))
            elif self._state in ("idle", "standby"):
                self._schedule_resume()
        else:
            self._command_until = 0.0
            if self._capture == "standby":
                self._cancel_capture()
            self.earcons.play("done")
            if announce:
                self._flash(tr("Manos libres desactivado."))
            elif self._state == "standby":
                self._set_state("idle")

    def _schedule_resume(self) -> None:
        if self._handsfree and not self._handsfree_paused and self._chat is not None:
            self._resume_timer.start(self.RESUME_DELAY_MS)

    def _resume_standby(self) -> None:
        """Vuelve a abrir el micrófono en manos libres cuando no hay nada en curso."""
        if (not self._handsfree or self._handsfree_paused or self._chat is None
                or self.recorder.is_recording() or self._start_timer.isActive()
                or self._state not in ("idle", "standby")
                or self._chat.is_busy() or self._worker_running()):
            return
        if time.monotonic() < self._command_until:
            # Ventana para seguir hablando: tono y micrófono abierto sin palabra
            self._begin_capture("standby", tone=True)
        else:
            self._begin_capture("standby", tone=False)

    def _worker_running(self) -> bool:
        return any(w.isRunning() for w in self._threads)

    def _open_command_window(self, ms: int) -> None:
        self._command_until = time.monotonic() + ms / 1000
        self._window_timer.start(ms)

    def _on_command_window_closed(self) -> None:
        """Pasó la ventana sin que se empezara a hablar: volver a esperar la palabra."""
        self._command_until = 0.0
        if self._capture == "standby" and not self._speech_at and self._state == "listening":
            self.earcons.play("done")
            self._set_state("standby")

    # ── grabación ──

    def toggle_listening(self):
        """Botón del micrófono y atajo: hablar ya (con o sin manos libres)."""
        if self.recorder.is_recording() and self._capture == "manual":
            self.recorder.stop()
            return
        if not self.attach():
            # El chat se crea bajo demanda: abrirlo y volver a intentarlo
            if hasattr(self._main, "toggle_chat_panel"):
                self._main.toggle_chat_panel()
            if not self.attach():
                return
        self.show_chat()
        if self._state in ("transcribing", "thinking"):
            return
        self._cancel_capture()
        self._begin_capture("manual", tone=True)

    def _begin_capture(self, kind: str, tone: bool) -> None:
        """Abre el micrófono; con tono, después de que suene (para no grabarlo)."""
        self._pending_capture = kind
        if kind == "manual" or time.monotonic() < self._command_until:
            self._set_state("listening")
        else:
            self._set_state("standby")
        if tone:
            self.earcons.play("wake")
            self._start_timer.start(Earcons.duration_ms("wake") + 120)
        else:
            self._start_pending_capture()

    def _start_pending_capture(self) -> None:
        kind, self._pending_capture = self._pending_capture, ""
        if not kind or self.recorder.is_recording():
            return
        self._capture = kind
        self._speech_at = 0.0
        device = get_setting("input_device")
        self.recorder.start(bytes.fromhex(device) if device else b"", continuous=(kind == "standby"))
        if not self.recorder.is_recording():
            self._capture = ""

    def _cancel_capture(self) -> None:
        self._start_timer.stop()
        self._pending_capture = ""
        if self.recorder.is_recording():
            self._quiet_cancel = True
            self.recorder.cancel()
            self._quiet_cancel = False
        self._capture = ""

    def _on_speech_started(self) -> None:
        self._speech_at = time.monotonic()

    def _on_recorded(self, wav: bytes):
        kind, self._capture = self._capture, ""
        self._window_timer.stop()
        self._as_command = kind == "manual" or (self._speech_at and self._speech_at < self._command_until)
        self._command_until = 0.0
        if kind == "manual" or self._as_command:
            self._set_state("transcribing")
        self._worker = TranscribeWorker(
            wav, get_setting("stt_url"), get_setting("stt_model"), get_setting("language"),
            get_setting("stt_key"),
            prompt=transcription_prompt(self._wake_word(), get_setting("language") or "es"),
            parent=self)
        self._worker.done.connect(self._on_transcribed)
        self._worker.failed.connect(self._on_transcribe_failed)
        self._track(self._worker)
        self._worker.start()

    def _track(self, worker):
        """Mantiene la referencia hasta que el hilo termina (evita destruir un QThread vivo)."""
        self._threads.append(worker)

        def _done(w=worker):
            if w in self._threads:
                self._threads.remove(w)
            w.deleteLater()
            if self._state in ("idle", "standby"):
                self._schedule_resume()
        worker.finished.connect(_done)

    def _on_record_cancelled(self, reason: str):
        if self._quiet_cancel:
            return
        self._capture = ""
        self.earcons.play("done")
        self._set_state("idle", reason)
        QTimer.singleShot(3000, self._restore_placeholder_if_idle)

    def _restore_placeholder_if_idle(self):
        if self._state == "idle" and self._chat is not None:
            self._chat.message_input.setPlaceholderText(self._placeholder)

    def _on_transcribed(self, text: str):
        if self._chat is None:
            return
        self._handsfree_paused = False
        # Sin manos libres solo se graba al pulsar: todo lo dicho es una orden
        as_command = self._as_command or not self._handsfree
        if is_hallucination(text):
            text = ""      # ruido que Whisper ha convertido en «¡Suscríbete!» o «Gracias»
            if not as_command:
                self._set_state("standby")
                self._schedule_resume()
                return
        matched, rest = split_wake(text, self._wake_word())
        if matched:
            command = rest
            if not command:
                # Solo la palabra: tono y a esperar la orden
                if self._handsfree:
                    self._open_command_window(self.COMMAND_WINDOW_MS)
                    self._set_state("idle")
                else:
                    self._begin_capture("manual", tone=True)
                return
        elif as_command:
            command = (text or "").strip()
        else:
            # Lo que se oye sin la palabra de activación no es para el navegador
            self._set_state("standby")
            self._schedule_resume()
            return
        if not command:
            self._set_state("idle", tr("No he entendido nada. Inténtalo de nuevo."))
            QTimer.singleShot(3000, self._restore_placeholder_if_idle)
            return
        if self._handle_voice_command(command):
            return
        command = dictated_symbols(command)
        self._voice_turn = True
        self._set_state("thinking")
        self._followup_pending = self._handsfree
        self._chat.submit_message(command, source="voice")
        # Las órdenes directas se resuelven dentro de submit_message
        QTimer.singleShot(0, self._end_turn_if_idle)

    def _handle_voice_command(self, command: str) -> bool:
        """Órdenes sobre la propia voz: no van al asistente."""
        action = parse_voice_command(command)
        if action is None:
            return False
        if action == "handsfree_off":
            self.set_handsfree(False)
        elif action == "handsfree_on":
            self.set_handsfree(True)
        else:  # stop
            # «Para» / «cancela» también responde «no» a una acción pendiente de confirmar
            cancel = getattr(self._chat, "cancel_pending_action", None)
            self.earcons.play("done")
            if callable(cancel) and cancel():
                self._flash(tr("De acuerdo, no lo hago."))
            else:
                self._set_state("idle")
        return True

    def _on_transcribe_failed(self, message: str):
        if self._handsfree and not self._as_command:
            # Sin servidor, manos libres repetiría el error con cada ruido: en pausa
            self._handsfree_paused = True
            self._cancel_capture()
            message = tr("Manos libres en pausa: {error}", error=message)
        self._report_error(message)

    def _on_record_failed(self, message: str):
        if self._handsfree:
            self._handsfree_paused = True
            self._cancel_capture()
        self._report_error(message)

    def _report_error(self, message: str):
        """Los errores van a la conversación, con la pista para resolverlos."""
        self._capture = ""
        self.earcons.play("error")
        self._set_state("idle")
        if self._chat is not None:
            self._chat.add_message_to_chat(
                "System", message + " " + tr("Revisa los ajustes en la pestaña «Voz»."), "error")

    def cleanup(self):
        self._resume_timer.stop()
        self._window_timer.stop()
        self._cancel_capture()
        self.detach()
        # Esperar a los hilos en curso para no destruir un QThread vivo
        for w in list(self._threads):
            for sig in ("done", "failed"):
                try:
                    getattr(w, sig).disconnect()
                except (AttributeError, RuntimeError, TypeError):
                    pass
            w.wait(3000)
