"""Тесты голоса без интернета: запросы к ElevenLabs подменяются."""

import voice


class Resp:
    def __init__(self, code=200, payload=None, content=b"", text=""):
        self.status_code, self._payload, self.content, self.text = code, payload, content, text

    def json(self):
        if self._payload is None:
            raise ValueError
        return self._payload


def test_enabled_depends_on_key(monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    assert not voice.enabled()
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_test")
    assert voice.enabled()


def test_transcribe_request(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_test")
    monkeypatch.delenv("VOICE_LANGUAGE", raising=False)
    seen = {}

    def fake_post(url, **k):
        seen.update(url=url, **k)
        return Resp(payload={"text": "  Что у меня на завтра?  "})

    monkeypatch.setattr(voice.requests, "post", fake_post)
    assert voice.transcribe(b"OggS...") == "Что у меня на завтра?"
    assert seen["url"] == voice.STT_URL
    assert seen["headers"] == {"xi-api-key": "sk_test"}
    assert seen["data"]["model_id"] == "scribe_v2" and "language_code" not in seen["data"]
    assert seen["files"]["file"][1] == b"OggS..."

    monkeypatch.setenv("VOICE_LANGUAGE", "ru")
    voice.transcribe(b"x")
    assert seen["data"]["language_code"] == "ru"


def test_errors_are_friendly(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_test")
    monkeypatch.setattr(voice.requests, "post", lambda url, **k: Resp(401, text="unauthorized"))
    for action in (lambda: voice.transcribe(b"x"), lambda: voice.synthesize("привет")):
        try:
            action()
        except voice.VoiceError as e:
            assert "401" in str(e) and "кредиты" in str(e)
        else:
            raise AssertionError("ожидалась VoiceError")
    monkeypatch.delenv("ELEVENLABS_API_KEY")
    try:
        voice.synthesize("привет")
    except voice.VoiceError as e:
        assert "ELEVENLABS_API_KEY" in str(e)


def test_synthesize_request(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_test")
    for name in ("ELEVENLABS_VOICE_ID", "ELEVENLABS_MODEL", "ELEVENLABS_FORMAT"):
        monkeypatch.delenv(name, raising=False)
    seen = {}

    def fake_post(url, **k):
        seen.update(url=url, **k)
        return Resp(content=b"OggS-audio")

    monkeypatch.setattr(voice.requests, "post", fake_post)
    assert voice.synthesize("Добрый день, сэр.") == b"OggS-audio"
    assert seen["url"].endswith("/" + voice.DEFAULT_VOICE)
    assert seen["params"] == {"output_format": "opus_48000_64"}
    assert seen["json"] == {"text": "Добрый день, сэр.", "model_id": "eleven_multilingual_v2"}

    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "myvoice")
    voice.synthesize("x", output_format="mp3_44100_128")
    assert seen["url"].endswith("/myvoice") and seen["params"]["output_format"] == "mp3_44100_128"


def test_speech_text_cleans_markdown():
    text = ("## План\n**Важно:** встреча в *9:00*.\n- первый пункт\n- второй\n"
            "```python\nprint(1)\n```\nПодробнее [тут](https://example.com) и https://x.y/z")
    spoken = voice.speech_text(text, limit=1000)
    for junk in ("#", "*", "```", "print(1)", "https://", "- "):
        assert junk not in spoken
    assert "встреча в 9:00" in spoken and "Код — в тексте" in spoken and "тут" in spoken


def test_speech_text_cuts_long_answers_by_sentence():
    text = "Первое предложение. " * 100
    spoken = voice.speech_text(text, limit=200)
    assert len(spoken) < 250
    assert spoken.endswith("Остальное — в тексте.")
    assert "Первое предложение. Остальное" in spoken  # обрезали по концу предложения
