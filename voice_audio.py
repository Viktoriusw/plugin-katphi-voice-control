#!/usr/bin/env python3
"""
Audio del control por voz: grabación con detección de silencio, transcripción
(servidor local con API /v1/audio/transcriptions) y lectura en voz alta.

Solo usa Qt Multimedia, Qt TextToSpeech y requests, que ya van en el navegador:
un plugin no puede añadir librerías nativas al ejecutable.
"""
from __future__ import annotations

import array
import io
import math
import re
import time
import wave

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices

try:
    from PySide6.QtTextToSpeech import QTextToSpeech
    TTS_AVAILABLE = True
except ImportError:  # navegadores <= 3.5.2 no incluyen el módulo
    QTextToSpeech = None
    TTS_AVAILABLE = False


# ── Grabación ────────────────────────────────────────────────────────────────

class VoiceRecorder(QObject):
    """Graba del micrófono hasta que el usuario deja de hablar.

    Calibra el ruido de fondo durante los primeros 300 ms, considera voz lo que
    supera ese nivel con margen, y termina tras SILENCE_MS de silencio después de
    haber oído voz. Emite el audio como WAV mono de 16 bits.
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

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        self._io = None
        self._format = None
        self._frames = bytearray()
        self._recording = False
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._poll)

    @staticmethod
    def input_devices():
        return QMediaDevices.audioInputs()

    def is_recording(self) -> bool:
        return self._recording

    def start(self, device_id: bytes = b"") -> None:
        if self._recording:
            return
        device = QMediaDevices.defaultAudioInput()
        if device_id:
            for d in QMediaDevices.audioInputs():
                if bytes(d.id()) == device_id:
                    device = d
                    break
        if device.isNull():
            self.failed.emit("No se ha encontrado ningún micrófono.")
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
            self.failed.emit("No se pudo abrir el micrófono.")
            self._cleanup()
            return

        self._frames = bytearray()
        self._recording = True
        self._started_at = time.monotonic()
        self._noise_levels = []
        self._threshold = None
        self._speech_seen = False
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
            self.cancelled.emit("No se ha detectado voz.")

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
            self._noise_levels.append(rms)
            if elapsed_ms >= self.CALIBRATION_MS:
                noise = sum(self._noise_levels) / max(1, len(self._noise_levels))
                self._threshold = max(self.MIN_THRESHOLD, noise * 3)
            return

        now = time.monotonic()
        if rms >= self._threshold:
            if not self._speech_seen:
                self._speech_seen = True
                self.speech_started.emit()
            self._last_voice_at = now

        if self._speech_seen and (now - self._last_voice_at) * 1000 >= self.SILENCE_MS:
            self.stop()
        elif not self._speech_seen and elapsed_ms >= self.NO_SPEECH_TIMEOUT_MS:
            self.cancel("No se ha detectado voz.")
        elif elapsed_ms >= self.MAX_DURATION_MS:
            self.stop()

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
                 api_key: str = "", parent=None):
        super().__init__(parent)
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
        try:
            r = requests.post(self._url, headers=headers, data=data,
                              files={"file": ("voz.wav", self._wav, "audio/wav")}, timeout=60,
                              proxies=_proxies(self._url))
        except requests.ConnectionError:
            self.failed.emit(f"No hay servidor de transcripción en {self._url}.")
            return
        except requests.Timeout:
            self.failed.emit("El servidor de transcripción no ha respondido a tiempo.")
            return
        except Exception as e:
            self.failed.emit(f"Error de transcripción: {e}")
            return
        if r.status_code != 200:
            self.failed.emit(f"El servidor de transcripción respondió {r.status_code}: {r.text[:200]}")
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
        return False, f"No hay ningún servidor escuchando en {url}."
    if r.status_code == 200:
        try:
            models = [m.get("id") for m in r.json().get("data", [])]
        except ValueError:
            models = []
        return True, "Servidor accesible." + (f" Modelos: {', '.join(models[:5])}" if models else "")
    return False, f"El servidor respondió {r.status_code} en {url}."


# ── Voz de respuesta ─────────────────────────────────────────────────────────

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://)?[^)]+\)")
_URL_RE = re.compile(r"https?://\S+|www\.\S+")


def speakable_text(text: str, max_chars: int = 500) -> str:
    """Texto apto para leer en voz alta: sin markdown, sin URLs y recortado por frases."""
    text = _MD_LINK_RE.sub(r"\1", text or "")
    text = _URL_RE.sub("", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return (cut[:end + 1] if end > max_chars // 3 else cut.rsplit(" ", 1)[0] + "...").strip()


class Speaker(QObject):
    """Envoltorio de QTextToSpeech (motor del sistema: speech-dispatcher, SAPI...)."""

    speaking_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tts = QTextToSpeech(self) if TTS_AVAILABLE else None
        if self._tts is not None:
            self._tts.stateChanged.connect(
                lambda s: self.speaking_changed.emit(s == QTextToSpeech.State.Speaking))

    @property
    def available(self) -> bool:
        return self._tts is not None

    def voices(self) -> list:
        return list(self._tts.availableVoices()) if self._tts else []

    def configure(self, language: str = "es", voice_name: str = "", rate: float = 0.0):
        if not self._tts:
            return
        for locale in self._tts.availableLocales():
            if locale.name().startswith(language):
                self._tts.setLocale(locale)
                break
        if voice_name:
            for v in self._tts.availableVoices():
                if v.name() == voice_name:
                    self._tts.setVoice(v)
                    break
        self._tts.setRate(max(-1.0, min(1.0, rate)))

    def say(self, text: str):
        text = speakable_text(text)
        if self._tts and text:
            self._tts.stop()
            self._tts.say(text)

    def stop(self):
        if self._tts:
            self._tts.stop()
