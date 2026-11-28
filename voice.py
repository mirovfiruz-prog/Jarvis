"""
Голос для Джарвиса через ElevenLabs.

transcribe()  — голосовое сообщение -> текст (Speech to Text).
synthesize()  — текст ответа -> голосовое сообщение (Text to Speech).

Нужен ключ ELEVENLABS_API_KEY с доступами Text to Speech и Speech to Text.
Без ключа бот работает как раньше, только с текстом.
"""

import re

import requests

from jarvis import env

STT_URL = "https://api.elevenlabs.io/v1/speech-to-text"
TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
TIMEOUT = 90

DEFAULT_VOICE = "onwK4e9ZLuTAKqWW03F9"     # Daniel — британский мужской голос из стандартных
DEFAULT_TTS_MODEL = "eleven_multilingual_v2"  # хорошо говорит по-русски
DEFAULT_STT_MODEL = "scribe_v2"
DEFAULT_FORMAT = "opus_48000_64"          # OGG/Opus — родной формат голосовых Telegram
FALLBACK_FORMAT = "mp3_44100_128"
DEFAULT_MAX_CHARS = 1200                  # длиннее не озвучиваем, чтобы беречь кредиты


class VoiceError(Exception):
    """Понятная ошибка голоса для пользователя."""


def enabled():
    return bool(env("ELEVENLABS_API_KEY"))


def _key():
    key = env("ELEVENLABS_API_KEY")
    if not key:
        raise VoiceError("Не задан ELEVENLABS_API_KEY")
    return key


def _explain(r, what):
    if r.status_code == 401:
        hint = ("ключ ElevenLabs не подходит, у него нет доступа к "
                f"{what} или закончились кредиты")
    elif r.status_code == 429:
        hint = "слишком много запросов к ElevenLabs, попробуйте через минуту"
    else:
        hint = f"{r.text[:200]}"
    return VoiceError(f"ElevenLabs ({what}) вернул ошибку {r.status_code}: {hint}")


def transcribe(audio, filename="voice.ogg", mime="audio/ogg"):
    """Распознаёт речь. Язык определяется сам; можно закрепить VOICE_LANGUAGE=ru."""
    data = {"model_id": env("ELEVENLABS_STT_MODEL", DEFAULT_STT_MODEL), "tag_audio_events": "false"}
    language = env("VOICE_LANGUAGE")
    if language:
        data["language_code"] = language
    try:
        r = requests.post(
            STT_URL,
            headers={"xi-api-key": _key()},
            data=data,
            files={"file": (filename, audio, mime)},
            timeout=TIMEOUT,
        )
    except requests.RequestException as e:
        raise VoiceError(f"ElevenLabs недоступен: {e.__class__.__name__}") from None
    if r.status_code != 200:
        raise _explain(r, "Speech to Text")
    try:
        return (r.json().get("text") or "").strip()
    except ValueError:
        raise VoiceError("ElevenLabs прислал непонятный ответ") from None


def speech_text(text, limit=None):
    """Готовит ответ к озвучке: убирает markdown, код и ссылки,
    длинный ответ обрезает по концу предложения."""
    if limit is None:
        try:
            limit = int(env("VOICE_MAX_CHARS", str(DEFAULT_MAX_CHARS)))
        except ValueError:
            limit = DEFAULT_MAX_CHARS
    text = re.sub(r"```.*?```", " Код — в тексте. ", text, flags=re.DOTALL)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)       # [текст](ссылка) -> текст
    text = re.sub(r"https?://\S+", "ссылка в тексте", text)
    text = re.sub(r"^\s*#+\s*", "", text, flags=re.MULTILINE)  # заголовки
    text = re.sub(r"^\s*[-*•]\s+", "", text, flags=re.MULTILINE)  # пункты списков
    text = re.sub(r"[*_`|>]+", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text).strip()
    if len(text) <= limit:
        return text
    cut = max(text.rfind(p, 0, limit) for p in (". ", "! ", "? ", ".\n", "!\n", "?\n"))
    if cut < limit // 3:
        cut = text.rfind(" ", 0, limit)
    if cut <= 0:
        cut = limit
    return text[: cut + 1].strip() + " Остальное — в тексте."


def synthesize(text, output_format=None):
    """Озвучивает текст. Возвращает байты аудио."""
    voice_id = env("ELEVENLABS_VOICE_ID", DEFAULT_VOICE)
    fmt = output_format or env("ELEVENLABS_FORMAT", DEFAULT_FORMAT)
    try:
        r = requests.post(
            TTS_URL.format(voice_id=voice_id),
            params={"output_format": fmt},
            headers={"xi-api-key": _key(), "content-type": "application/json"},
            json={"text": text, "model_id": env("ELEVENLABS_MODEL", DEFAULT_TTS_MODEL)},
            timeout=TIMEOUT,
        )
    except requests.RequestException as e:
        raise VoiceError(f"ElevenLabs недоступен: {e.__class__.__name__}") from None
    if r.status_code != 200:
        raise _explain(r, "Text to Speech")
    if not r.content:
        raise VoiceError("ElevenLabs прислал пустое аудио")
    return r.content
