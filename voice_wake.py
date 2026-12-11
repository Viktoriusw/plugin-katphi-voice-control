#!/usr/bin/env python3
"""
Palabra de activación y órdenes propias del control por voz (sin Qt, probables).

En manos libres todo lo que se oye se transcribe, pero solo se atiende lo que
empieza por la palabra de activación («Katphi, abre el segundo»). La
transcripción no siempre la escribe igual («Cat fi», «Katfi», «Catphy»...), así
que se compara una clave fonética con cierta tolerancia.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Optional, Tuple

DEFAULT_WAKE_WORD = "Katphi"
MATCH_RATIO = 0.8
# Saludos que pueden ir delante: «oye Katphi», «hey Katphi», «ok Katphi»
# (Whisper escribe a menudo «Ode» u «Oie» por «Oye»)
_LEADING = {"oye", "oie", "ode", "oi", "oiga", "eh", "hey", "ey", "ok", "okay", "vale", "hola",
            "hi", "hello"}

# Frases que Whisper se inventa con silencio o ruido (aprendidas de subtítulos de vídeos)
_HALLUCINATIONS = re.compile(
    r"^(?:(?:suscribete|suscribanse|subscribe)(?: al canal)?|gracias por ver(?: el video)?|"
    r"gracias por su atencion|gracias|muchas gracias|thank you|thanks for watching|"
    r"subtitulos (?:realizados|creados) por .*|.*amara org.*|musica|music|aplausos|"
    r"hasta la proxima|nos vemos|adios|bye)$")


def normalize(text: str) -> str:
    """Minúsculas, sin acentos ni signos: «¡Katphi, ábrelo!» -> «katphi abrelo»."""
    text = unicodedata.normalize("NFD", (text or "").lower())
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def phonetic_key(text: str) -> str:
    """Clave aproximada de cómo suena: «Katphi», «Cat fi» y «Catfy» dan «catfi»."""
    t = normalize(text).replace(" ", "")
    for a, b in (("ph", "f"), ("qu", "c"), ("k", "c"), ("y", "i"), ("ie", "i"), ("ee", "i"),
                 ("v", "b"), ("z", "s"), ("h", "")):
        t = t.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", t)   # «caffi» -> «cafi»


def split_wake(text: str, wake_word: str = DEFAULT_WAKE_WORD) -> Tuple[bool, str]:
    """¿Empieza el texto por la palabra de activación? Devuelve (sí/no, resto de la orden).
    El resto conserva mayúsculas y acentos del original."""
    words = (text or "").split()
    target = phonetic_key(wake_word or DEFAULT_WAKE_WORD)
    if not words or not target:
        return False, ""
    start = 1 if normalize(words[0]) in _LEADING and len(words) > 1 else 0
    target_words = max(1, len((wake_word or DEFAULT_WAKE_WORD).split()))
    # La palabra puede llegar partida en varias («Cat fi», «ca t fi»): se elige la
    # coincidencia más exacta y, a igualdad, la más corta («Katphi a la...» no se come la «a»)
    best_n, best_ratio = 0, 0.0
    for n in range(1, target_words + 3):
        if start + n > len(words):
            break
        key = phonetic_key(" ".join(words[start:start + n]))
        ratio = difflib.SequenceMatcher(None, key, target).ratio() if key else 0.0
        if ratio > best_ratio:
            best_n, best_ratio = n, ratio
    if best_ratio < MATCH_RATIO:
        return False, ""
    return True, " ".join(words[start + best_n:]).strip(" ,.;:!?¡¿-–—")


# Órdenes del propio control por voz (texto normalizado completo)
_VOICE_COMMANDS = [
    (r"(?:deja|dejar) de escuchar|no escuches mas|(?:desactiva|desactivar|apaga|apagar|quita|quitar)"
     r" (?:el )?(?:modo )?manos libres|stop listening|turn off hands free", "handsfree_off"),
    (r"(?:activa|activar|enciende|encender|pon|poner) (?:el )?(?:modo )?manos libres|"
     r"escucha siempre|start listening|turn on hands free", "handsfree_on"),
    (r"para|parar|callate|silencio|basta|stop|cancela|cancelar|olvidalo|nada", "stop"),
]
_VOICE_COMMANDS = [(re.compile(rf"^(?:(?:por favor|porfa|please) )?(?:{rx})(?: (?:por favor|porfa|please))?$"), name)
                   for rx, name in _VOICE_COMMANDS]


def transcription_prompt(wake_word: str = DEFAULT_WAKE_WORD, language: str = "es") -> str:
    """Contexto para Whisper. Una frase de ejemplo con la palabra en uso funciona mucho
    mejor que la palabra sola: sola, Whisper la toma por texto ya dicho y la omite."""
    w = (wake_word or DEFAULT_WAKE_WORD).strip()
    # El correo de ejemplo enseña a Whisper a escribir «@» y no la palabra «arroba»
    if language == "en":
        return f"{w}, open a new tab. {w}, scroll down. My email is ana.lopez@gmail.com."
    return f"{w}, abre una pestaña. {w}, baja la página. Mi correo es ana.lopez@gmail.com."


_EMAIL_DICTATED = re.compile(
    r"((?:[\w+-]+ +(?:punto|gui[oó]n bajo|gui[oó]n) +)*[\w.+-]+?) *\barroba\b[ .]*|"   # «ana punto lopez arroba …»
    r"(\b[\w.+-]+?)arroba\.?",                                                    # pegado: «bigrosdevarroba…»
    re.IGNORECASE)
_EMAIL_DOMAIN = re.compile(r" *([\w-]+(?:(?: *\. *| +punto +)[a-z]{2,10})+)\b", re.IGNORECASE)


def _email_part(text: str) -> str:
    text = re.sub(r" *\bpunto\b *", ".", text, flags=re.IGNORECASE)
    text = re.sub(r" *\bgui[oó]n bajo\b *", "_", text, flags=re.IGNORECASE)
    text = re.sub(r" *\bgui[oó]n\b *", "-", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", "", text).lower()


def dictated_symbols(text: str) -> str:
    """Correos dictados: «ana arroba gmail punto com» o «bigrosdevarrobaproton.me» → ana@gmail.com.
    Solo se cambia si detrás de «arroba» hay un dominio (algo.tld), para no tocar otras palabras."""
    if not text or "arroba" not in text.lower():
        return text
    out, pos = [], 0
    for m in _EMAIL_DICTATED.finditer(text):
        if m.start() < pos:
            continue
        dom = _EMAIL_DOMAIN.match(text, m.end())
        user = m.group(1) or m.group(2) or ""
        if not dom or not user.strip():
            continue
        out.append(text[pos:m.start()])
        out.append(_email_part(user) + "@" + _email_part(dom.group(1)))
        pos = dom.end()
    out.append(text[pos:])
    return "".join(out)


def is_hallucination(text: str) -> bool:
    """¿Es una frase típica que Whisper inventa sobre silencio o ruido?"""
    t = normalize(text)
    if not t:
        return True
    # «¡Suscríbete! ¡Suscríbete!»: la misma frase repetida
    words = t.split()
    half = len(words) // 2
    if half and len(words) % 2 == 0 and words[:half] == words[half:]:
        t = " ".join(words[:half])
    return bool(_HALLUCINATIONS.match(t))


def parse_voice_command(text: str) -> Optional[str]:
    """Orden sobre la propia voz («deja de escuchar», «para») o None."""
    t = normalize(text)
    for rx, name in _VOICE_COMMANDS:
        if rx.match(t):
            return name
    return None
