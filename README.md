# Control por voz

Plugin gratuito para el navegador [Katphi](https://katphi.com).

| | |
|---|---|
| Identificador | `voice_control` |
| Versión | 1.2.0 |
| Tipo | Gratuito (incluido en el navegador) |
| Navegador mínimo | 3.5.3 |

Usa Katphi con la voz dentro del asistente de IA: el micrófono está en el propio chat del asistente (junto al botón de enviar) y los ajustes en su pestaña «Voz». Katphi no habla: reconoce lo que dices y el asistente responde por escrito en el chat. La voz se transcribe con un servidor local compatible con Whisper y el asistente usa el modelo que tengas configurado.

## Funciones

- Pulsa para hablar (botón del chat o Ctrl+Shift+Espacio)
- Manos libres: palabra de activación, grabación continua y tonos de aviso
- Fin de frase automático al dejar de hablar
- Transcripción local con cualquier servidor compatible con /v1/audio/transcriptions
- Todas las órdenes del asistente: navegar, clic por número, dictar y rellenar formularios, leer la página por apartados, buscar con el buscador de la web y usar los plugins (Scraping, Translator, AdBlock...)
- Correos y símbolos dictados («x arroba proton punto me» → x@proton.me)
- «Para» o «cancela» detienen la acción en curso

## Instalación

Viene incluido en el navegador (carpeta `plugins/`). No necesita cuenta ni licencia.

## Licencia

Código abierto con licencia [MIT](LICENSE). Forma parte de
[Katphi Browser](https://github.com/Viktoriusw/katphi-browser): el navegador y todos sus plugins
son de código abierto.
