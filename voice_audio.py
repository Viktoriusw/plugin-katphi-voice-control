#!/usr/bin/env python3
"""
Audio del control por voz: grabación con detección de silencio, transcripción
(servidor local con API /v1/audio/transcriptions) y tonos de aviso.

Solo usa Qt Multimedia y requests, que ya van en el navegador:
un plugin no puede añadir librerías nativas al ejecutable.
"""
from __future__ import annotations

from voice_control_i18n import tr
import array
import io
import logging
import math
import re
import time
import wave

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices

logger = logging.getLogger("voice_control")

# ── Grabación ────────────────────────────────────────────────────────────────

class VoiceRecorder(QObject):
    """Graba del micrófono hasta que el usuario deja de hablar.

    Calibra el ruido de fondo durante los primeros 300 ms, considera voz lo que
    supera ese nivel con margen, y termina tras SILENCE_MS de silencio después de
    haber oído voz. Emite el audio como WAV mono de 16 bits.

    En modo continuo (manos libres) no se rinde si nadie habla: espera la voz
    indefinidamente y solo guarda el último PREROLL_MS antes de que empiece, para
    no acumular minutos de silencio ni cortar la primera sílaba.
    """

    level_changed = Signal(float)   # 0..1, para el indicador de nivel
    speech_started = Signal()
    finished = Signal(bytes)        # WAV completo
    cancelled = Signal(str)         # motivo (sin voz, detenido por el usuario...)
    failed = Signal(str)

    CALIBRATION_MS = 300
    SILENCE_MS = 900
    NO_SPEECH_TIMEOUT_MS = 7000
    MAX_DURATION_MS = 20000
    MIN_THRESHOLD = 0.012           # RMS normalizado mínimo para considerar voz
    MAX_THRESHOLD = 0.045           # aunque se hable durante la calibración, la voz normal lo supera
    PREROLL_MS = 500                # audio previo a la voz que se conserva (modo continuo)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        self._io = None
        self._format = None
        self._frames = bytearray()
        self._recording = False
        self._continuous = False
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._poll)

    @staticmethod
    def input_devices():
        return QMediaDevices.audioInputs()

    def is_recording(self) -> bool:
        return self._recording

    def start(self, device_id: bytes = b"", continuous: bool = False) -> None:
        if self._recording:
            return
        self._continuous = continuous
        device = QMediaDevices.defaultAudioInput()
        if device_id:
            for d in QMediaDevices.audioInputs():
                if bytes(d.id()) == device_id:
                    device = d
                    break
        if device.isNull():
            self.failed.emit(tr("No se ha encontrado ningún micrófono."))
            return

        fmt = QAudioFormat()
        fmt.setSampleRate(16000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.Int16)
        if not device.isFormatSupported(fmt):
            fmt = device.preferredFormat()
        self._format = fmt

        self._source = QAudioSource(device, fmt, self)
        self._io = self._source.start()
        if self._io is None:
            self.failed.emit(tr("No se pudo abrir el micrófono."))
            self._cleanup()
            return

        self._frames = bytearray()
        self._recording = True
        self._started_at = time.monotonic()
        self._noise_levels = []
        self._threshold = None
        self._peak = 0.0
        self._device_name = device.description()
        self._speech_seen = False
        self._speech_started_at = None
        self._last_voice_at = None
        self._timer.start()

    def stop(self) -> None:
        """Detiene la grabación y entrega lo grabado (si hubo voz)."""
        if not self._recording:
            return
        self._read_pending()
        speech = self._speech_seen
        wav = self._to_wav()
        self._cleanup()
        if speech:
            self.finished.emit(wav)
        else:
            self._log_no_speech()
            self.cancelled.emit(tr("No se ha detectado voz."))

    def cancel(self, reason: str = "Cancelado.") -> None:
        if self._recording:
            self._cleanup()
            self.cancelled.emit(reason)

    # ── interno ──

    def _cleanup(self):
        self._timer.stop()
        self._recording = False
        if self._source is not None:
            self._source.stop()
            self._source.deleteLater()
        self._source = None
        self._io = None

    def _read_pending(self) -> bytes:
        if self._io is None:
            return b""
        data = bytes(self._io.readAll())
        self._frames.extend(data)
        return data

    def _samples(self, data: bytes) -> list:
        """Muestras mono normalizadas a -1..1 según el formato del dispositivo."""
        fmt = self._format.sampleFormat()
        channels = max(1, self._format.channelCount())
        if fmt == QAudioFormat.Int16:
            arr, scale = array.array("h"), 32768.0
        elif fmt == QAudioFormat.Int32:
            arr, scale = array.array("i"), 2147483648.0
        elif fmt == QAudioFormat.Float:
            arr, scale = array.array("f"), 1.0
        else:  # UInt8
            return [(b - 128) / 128.0 for b in data[::channels]]
        usable = len(data) - len(data) % (arr.itemsize * channels)
        arr.frombytes(data[:usable])
        return [arr[i] / scale for i in range(0, len(arr), channels)]

    def _poll(self):
        data = self._read_pending()
        elapsed_ms = (time.monotonic() - self._started_at) * 1000
        samples = self._samples(data) if data else []
        rms = math.sqrt(sum(s * s for s in samples) / len(samples)) if samples else 0.0
        self.level_changed.emit(min(1.0, rms * 8))

        if self._threshold is None:
            if samples:
                self._noise_levels.append(rms)
            if elapsed_ms >= self.CALIBRATION_MS and self._noise_levels:
                # El ruido de fondo es lo más bajo que se oye: si se empieza a hablar (o suena
                # el tono) durante la calibración, la media saldría alta y la voz no se detectaría
                levels = sorted(self._noise_levels)
                noise = levels[len(levels) // 4]
                self._threshold = min(self.MAX_THRESHOLD, max(self.MIN_THRESHOLD, noise * 3))
                logger.debug("Micrófono %s: ruido %.4f, umbral %.4f", self._device_name, noise, self._threshold)
                if levels[-1] >= self._threshold:
                    # Ya se estaba hablando al abrir el micrófono
                    self._speech_seen = True
                    self._speech_started_at = self._last_voice_at = time.monotonic()
                    self.speech_started.emit()
            return

        self._peak = max(self._peak, rms)

        now = time.monotonic()
        if rms >= self._threshold:
            if not self._speech_seen:
                self._speech_seen = True
                self._speech_started_at = now
                self.speech_started.emit()
            self._last_voice_at = now

        if self._speech_seen and (now - self._last_voice_at) * 1000 >= self.SILENCE_MS:
            self.stop()
        elif not self._speech_seen:
            if self._continuous:
                self._trim_preroll()
            elif elapsed_ms >= self.NO_SPEECH_TIMEOUT_MS:
                self._log_no_speech()
                self.cancel(tr("No se ha detectado voz."))
        elif (now - self._speech_started_at) * 1000 >= self.MAX_DURATION_MS:
            self.stop()

    def _log_no_speech(self):
        logger.info("Voz no detectada en %s: umbral %s, nivel máximo %.4f, formato %s Hz/%s canales",
                    self._device_name, f"{self._threshold:.4f}" if self._threshold else "sin calibrar",
                    self._peak, self._format.sampleRate() if self._format else "?",
                    self._format.channelCount() if self._format else "?")

    def _trim_preroll(self):
        """Descarta el silencio antiguo: solo se guarda el último PREROLL_MS."""
        keep = self._format.bytesForDuration(self.PREROLL_MS * 1000)
        frame = max(1, self._format.bytesPerFrame())
        keep -= keep % frame
        if len(self._frames) > keep:
            del self._frames[:len(self._frames) - keep]

    def _to_wav(self) -> bytes:
        """WAV mono de 16 bits con la frecuencia del dispositivo."""
        samples = self._samples(bytes(self._frames))
        pcm = array.array("h", (max(-32768, min(32767, int(s * 32767))) for s in samples))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self._format.sampleRate())
            w.writeframes(pcm.tobytes())
        return buf.getvalue()


# ── Transcripción ────────────────────────────────────────────────────────────

def transcriptions_url(base_url: str) -> str:
    """Acepta la raíz del servidor (http://localhost:8000), la raíz de la API
    (http://localhost:8000/v1) o la ruta completa."""
    url = (base_url or "").strip().rstrip("/")
    if url.endswith("/audio/transcriptions"):
        return url
    if not re.search(r"/v\d+$", url):
        url += "/v1"
    return url + "/audio/transcriptions"


class TranscribeWorker(QThread):
    """Envía el audio al servidor de transcripción sin bloquear la interfaz."""

    done = Signal(str)
    failed = Signal(str)

    def __init__(self, wav: bytes, base_url: str, model: str, language: str,
                 api_key: str = "", prompt: str = "", parent=None):
        super().__init__(parent)
        self._prompt = prompt
        self._wav = wav
        self._url = transcriptions_url(base_url)
        self._model = model
        self._language = language
        self._api_key = api_key

    def run(self):
        import requests
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        data = {"response_format": "json"}
        if self._model:
            data["model"] = self._model
        if self._language:
            data["language"] = self._language
        if self._prompt:  # vocabulario: ayuda a escribir bien la palabra de activación
            data["prompt"] = self._prompt
        try:
            r = requests.post(self._url, headers=headers, data=data,
                              files={"file": (tr("voz.wav"), self._wav, "audio/wav")}, timeout=60,
                              proxies=_proxies(self._url))
        except requests.ConnectionError:
            self.failed.emit(tr("No hay servidor de transcripción en {url}.", url=self._url))
            return
        except requests.Timeout:
            self.failed.emit(tr("El servidor de transcripción no ha respondido a tiempo."))
            return
        except Exception as e:
            self.failed.emit(tr("Error de transcripción: {e}", e=e))
            return
        if r.status_code != 200:
            self.failed.emit(tr("El servidor de transcripción respondió {status_code}: {value}", status_code=r.status_code, value=r.text[:200]))
            return
        try:
            text = r.json().get("text", "")
        except ValueError:
            text = r.text
        self.done.emit((text or "").strip())


def _proxies(url: str):
    """Con Tor activo, un servidor de transcripción remoto también va por Tor.
    Los servidores locales (localhost) nunca se enrutan. En navegadores sin
    net_proxy (versiones anteriores a 3.5.3) no se usa proxy."""
    try:
        from net_proxy import requests_proxies
    except ImportError:
        return None
    return requests_proxies(url)


def test_transcription_server(base_url: str, api_key: str = "") -> tuple:
    """Comprueba que el servidor responde. Devuelve (ok, mensaje)."""
    import requests
    url = transcriptions_url(base_url).rsplit("/audio/transcriptions", 1)[0] + "/models"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        r = requests.get(url, headers=headers, timeout=5, proxies=_proxies(url))
    except Exception:
        return False, tr("No hay ningún servidor escuchando en {url}.", url=url)
    if r.status_code == 200:
        try:
            models = [m.get("id") for m in r.json().get("data", [])]
        except ValueError:
            models = []
        return True, tr("Servidor accesible.") + (tr(" Modelos: {value}", value=', '.join(models[:5])) if models else "")
    return False, tr("El servidor respondió {status_code} en {url}.", status_code=r.status_code, url=url)


# ── Sonidos de aviso ─────────────────────────────────────────────────────────

class Earcons(QObject):
    """Tonos cortos para saber, sin mirar la pantalla, qué está haciendo la voz.

    "wake": te escucha (dos notas ascendentes); "done": deja de escuchar
    (descendentes); "error": algo ha fallado (nota grave). Se generan al vuelo y
    se reproducen con QAudioSink, sin archivos ni librerías extra.
    """

    RATE = 22050
    TONES = {
        "wake": ((660, 90), (880, 120)),
        "done": ((880, 90), (660, 120)),
        "error": ((330, 220),),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._playing = []   # (sink, buffer) vivos hasta que terminan

    @classmethod
    def pcm(cls, name: str) -> bytes:
        samples = array.array("h")
        for freq, ms in cls.TONES.get(name, ()):
            n = int(cls.RATE * ms / 1000)
            fade = max(1, int(cls.RATE * 0.01))
            for i in range(n):
                env = min(1.0, i / fade, (n - i) / fade)
                samples.append(int(0.25 * 32767 * env * math.sin(2 * math.pi * freq * i / cls.RATE)))
        return samples.tobytes()

    @staticmethod
    def duration_ms(name: str) -> int:
        return sum(ms for _, ms in Earcons.TONES.get(name, ()))

    def play(self, name: str) -> None:
        try:
            from PySide6.QtCore import QBuffer, QByteArray, QIODevice
            from PySide6.QtMultimedia import QAudio, QAudioSink
        except ImportError:
            return
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(self.RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.Int16)
        if not device.isFormatSupported(fmt):
            return
        buf = QBuffer(self)
        buf.setData(QByteArray(self.pcm(name)))
        buf.open(QIODevice.ReadOnly)
        sink = QAudioSink(device, fmt, self)
        entry = (sink, buf)
        self._playing.append(entry)

        def _state(state, e=entry):
            if state in (QAudio.State.IdleState, QAudio.State.StoppedState) and e in self._playing:
                self._playing.remove(e)
                for obj, method in ((e[0], "stop"), (e[0], "deleteLater"), (e[1], "deleteLater")):
                    try:
                        getattr(obj, method)()
                    except RuntimeError:  # ya destruido con su padre (al cerrar)
                        pass
        sink.stateChanged.connect(_state)
        sink.start(buf)
