#!/usr/bin/env python3
"""
Voice Control Plugin - navegar con la voz usando el asistente de Katphi.

Añade un micrófono a la barra de entrada del asistente de IA. Graba la voz, la
transcribe con un servidor local (API /v1/audio/transcriptions) y la envía al
asistente como un mensaje más, que ejecuta búsquedas, abre resultados, navega por
pestañas o pregunta al LLM configurado (p. ej. LM Studio).
"""

try:
    from voice_control_i18n import tr
except ImportError:  # carpeta del plugin aún fuera de sys.path
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
    from voice_control_i18n import tr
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
    """Control por voz dentro del asistente de IA: el micrófono está junto al botón
    de enviar del chat y los ajustes en su pestaña «Voz». No añade botón lateral
    ni panel propio: hablar es otra forma de escribirle al asistente."""

    def __init__(self):
        super().__init__()
        self.browser = None
        self.controller = None
        self._shortcut = None

    def get_metadata(self) -> PluginMetadata:
        return PluginMetadata(
            id="voice_control",
            name=tr("Control por voz"),
            version="1.2.0",
            author="Katphi Team",
            description=tr("Habla con el asistente de Katphi: micrófono en el chat y transcripción local"),
            permissions=["microphone", "ui_modification"],
            tags=["voice", "voz", "accessibility", "assistant"],
        )

    def initialize(self, browser_instance) -> bool:
        from voice_chat import VoiceChatController

        self.browser = browser_instance
        self.controller = VoiceChatController(browser_instance, browser_instance)
        self.controller.start()

        # Atajo global: abre el asistente y empieza/termina de hablar
        self._shortcut = QShortcut(QKeySequence(SHORTCUT), browser_instance)
        self._shortcut.setContext(Qt.ApplicationShortcut)
        self._shortcut.activated.connect(self.controller.toggle_listening)
        return True

    # Sin panel ni botón lateral: la interfaz vive en el asistente
    def get_panel(self):
        return None

    def get_sidebar_action(self):
        return None

    def shutdown(self) -> bool:
        if self._shortcut is not None:
            self._shortcut.setEnabled(False)
            self._shortcut.deleteLater()
            self._shortcut = None
        if self.controller is not None:
            self.controller.cleanup()
            self.controller.deleteLater()
            self.controller = None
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
