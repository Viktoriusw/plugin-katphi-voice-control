#!/usr/bin/env python3
"""
Voice Control Plugin - navegar con la voz usando el asistente de Katphi.

Graba la voz, la transcribe con un servidor local (API /v1/audio/transcriptions)
y envía el texto al asistente de navegación, que ejecuta búsquedas, abre
resultados, navega por pestañas o pregunta al LLM configurado (p. ej. LM Studio).
"""

import os
import sys

# La carpeta del plugin en sys.path para importar voice_audio / voice_panel
_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

from plugins.plugin_base import PluginBase, PluginMetadata
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut

SHORTCUT = "Ctrl+Shift+Space"


class VoiceControlPlugin(PluginBase):

    def __init__(self):
        super().__init__()
        self.browser = None
        self.panel = None
        self.sidebar_action = None
        self._shortcut = None

    def get_metadata(self) -> PluginMetadata:
        return PluginMetadata(
            id="voice_control",
            name="Control por voz",
            version="1.0.1",
            author="Katphi Team",
            description="Navega con la voz usando el asistente de Katphi y un modelo local",
            permissions=["microphone", "ui_modification"],
            tags=["voice", "voz", "accessibility", "assistant"],
        )

    def initialize(self, browser_instance) -> bool:
        from voice_panel import VoicePanel

        self.browser = browser_instance
        self.panel = VoicePanel(browser_instance)

        if hasattr(browser_instance, "_make_strip_action"):
            self.sidebar_action = browser_instance._make_strip_action(
                "mic", "Control por voz", self.toggle_panel)

        # Atajo global: empezar/terminar de hablar sin abrir el panel
        self._shortcut = QShortcut(QKeySequence(SHORTCUT), browser_instance)
        self._shortcut.setContext(Qt.ApplicationShortcut)
        self._shortcut.activated.connect(self.panel.toggle_listening)
        return True

    def get_panel(self):
        return self.panel

    def get_sidebar_action(self):
        return self.sidebar_action

    def toggle_panel(self):
        main = self.browser
        stack = getattr(main, "advanced_panel_stack", None)
        if stack is None:
            return
        if stack.currentWidget() is self.panel and stack.isVisible():
            main.hide_advanced_panel()
        else:
            main.show_advanced_panel(self.panel)

    def shutdown(self) -> bool:
        if self.panel is not None:
            self.panel.cleanup()
        if self._shortcut is not None:
            self._shortcut.setEnabled(False)
            self._shortcut.deleteLater()
            self._shortcut = None
        return True


_plugin_instance = None


def initialize_plugin():
    global _plugin_instance
    if _plugin_instance is None:
        _plugin_instance = VoiceControlPlugin()
    return True


def get_plugin_instance():
    return _plugin_instance


def shutdown_plugin():
    global _plugin_instance
    if _plugin_instance is not None:
        _plugin_instance.shutdown()
        _plugin_instance = None
    return True


# El gestor de plugins de versiones anteriores busca `shutdown` en el módulo
shutdown = shutdown_plugin
