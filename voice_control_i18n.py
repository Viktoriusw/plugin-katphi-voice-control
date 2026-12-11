"""
Textos del plugin voice_control en el idioma del navegador (español / inglés).

Los módulos del plugin importan ``from voice_control_i18n import tr``. Con un
navegador con i18n (3.6.2+) se registra este catálogo y tr() traduce; con un
navegador anterior tr() devuelve el texto en español tal cual.
Catálogo generado: EN = español -> inglés, ES = inglés -> español.
"""

EN = {
    ' Modelos: {value}': ' Models: {value}',
    'Ajustes guardados.': 'Settings saved.',
    'CONTROL POR VOZ': 'VOICE CONTROL',
    'Comprobando...': 'Checking...',
    'Control por voz': 'Voice control',
    'El asistente está trabajando...': 'The assistant is working...',
    'El control por voz necesita Katphi 3.5.3 o superior con el asistente activado.': 'Voice control needs Katphi 3.5.3 or later with the assistant enabled.',
    'El servidor de transcripción no ha respondido a tiempo.': "The transcription server didn't answer in time.",
    'El servidor de transcripción respondió {status_code}: {value}': 'The transcription server answered {status_code}: {value}',
    'El servidor respondió {status_code} en {url}.': 'The server answered {status_code} at {url}.',
    'Error de transcripción: {e}': 'Transcription error: {e}',
    'Guardar ajustes': 'Save settings',
    'Hablar (Ctrl+Shift+Espacio)': 'Speak (Ctrl+Shift+Space)',
    'Has dicho': 'You said',
    'Idioma': 'Language',
    'Micrófono': 'Microphone',
    'Modelo': 'Model',
    'Navega con la voz usando el asistente de Katphi y un modelo local': 'Browse with your voice using the Katphi assistant and a local model',
    'No hay ningún servidor escuchando en {url}.': 'There is no server listening at {url}.',
    'No hay servidor de transcripción en {url}.': 'There is no transcription server at {url}.',
    'No he entendido nada. Inténtalo de nuevo.': "I didn't understand anything. Try again.",
    'No se ha detectado voz.': 'No voice was detected.',
    'No se ha encontrado ningún micrófono.': 'No microphone was found.',
    'No se pudo abrir el micrófono.': 'Could not open the microphone.',
    'Opcional': 'Optional',
    'Predeterminado': 'Default',
    'Probar el servidor de transcripción': 'Test the transcription server',
    'Prueba: «busca recetas de lentejas», «abre el segundo», «resume esta página», «vuelve atrás», «cierra la pestaña», «baja», «pestaña 2».': 'Try: «search for lentil recipes», «open the second one», «summarise this page», «go back», «close the tab», «scroll down», «tab 2».',
    'Pulsa el micrófono o Ctrl+Shift+Espacio y habla': 'Press the microphone or Ctrl+Shift+Space and speak',
    'Respuesta': 'Answer',
    'Servidor accesible.': 'Server reachable.',
    'Servidor compatible con /v1/audio/transcriptions (speaches, whisper.cpp server, LocalAI...)': 'Server compatible with /v1/audio/transcriptions (speaches, whisper.cpp server, LocalAI...)',
    'Transcripción (servidor local)': 'Transcription (local server)',
    'Voz': 'Voice',
    'Habla con el asistente de Katphi: micrófono en el chat y transcripción local': 'Talk to the Katphi assistant: microphone in the chat and local transcription',
    'Pulsa el micrófono junto al botón de enviar, o Ctrl+Shift+Espacio desde cualquier sitio, y habla. Lo que digas y la respuesta aparecen en el chat.': 'Press the microphone next to the send button, or Ctrl+Shift+Space from anywhere, and speak. What you say and the answer appear in the chat.',
    'Inglés': 'English',
    'Detectar': 'Detect',
    'Español': 'Spanish',
    'Hablar ({shortcut})': 'Speak ({shortcut})',
    'Hablar con el asistente': 'Talk to the assistant',
    'Terminar de hablar': 'Stop speaking',
    'Escuchando... (pulsa el micrófono para terminar)': 'Listening... (press the microphone to finish)',
    'Transcribiendo...': 'Transcribing...',
    'Revisa los ajustes en la pestaña «Voz».': 'Check the settings in the «Voice» tab.',
    'Ajustes de voz': 'Voice settings',
    'Di «Katphi» y tu orden («Katphi, baja»), o solo «Katphi» y espera el tono. Tras cada respuesta puedes seguir hablando unos segundos sin repetirla. «Deja de escuchar» lo desactiva. Con manos libres el micrófono está siempre abierto y todo lo que se oye se envía al servidor de transcripción: usa uno local.': 'Say «Katphi» and your command («Katphi, scroll down»), or just «Katphi» and wait for the tone. After each answer you can keep talking for a few seconds without repeating it. «Stop listening» turns it off. In hands-free mode the microphone is always open and everything it hears is sent to the transcription server: use a local one.',
    'Escuchar siempre y atender a la palabra de activación': 'Always listen and respond to the wake word',
    'Hablar ({shortcut}). Clic derecho: manos libres y ajustes.': 'Speak ({shortcut}). Right-click: hands-free and settings.',
    'Manos libres': 'Hands-free',
    'Manos libres (di «{wake}»)': 'Hands-free (say «{wake}»)',
    'Manos libres activado. Di {wake} y tu orden.': 'Hands-free on. Say {wake} and your command.',
    'Manos libres activo: di «{wake}» o pulsa para hablar ya. Clic derecho para desactivarlo.': 'Hands-free on: say «{wake}» or press to speak now. Right-click to turn it off.',
    'Manos libres desactivado.': 'Hands-free off.',
    'De acuerdo, no lo hago.': "OK, I won't do it.",
    'Manos libres en pausa: {error}': 'Hands-free paused: {error}',
    'Manos libres: di «{wake}» y tu orden': 'Hands-free: say «{wake}» and your command',
    'Palabra de activación': 'Wake word',
    'Te escucho... (habla, o pulsa el micrófono para terminar)': "I'm listening... (speak, or press the microphone to finish)",
}

ES = {
}

try:
    from i18n import register_catalog as _register, tr  # noqa: F401
except ImportError:  # navegador sin i18n
    def tr(text, **kw):
        if not kw:
            return text
        try:
            return text.format(**kw)
        except (KeyError, IndexError, ValueError):
            return text
else:
    _register(EN, "en")
    _register(ES, "es")
