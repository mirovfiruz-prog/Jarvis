"""Тесты бота без интернета: Telegram API и Джарвис подменяются."""

import telegram_bot as tb


class FakeJarvis:
    def __init__(self):
        self.questions = []

    def ask(self, question, spoken=False):
        self.questions.append(question)
        self.spoken = spoken
        if question == "сломайся":
            raise tb.JarvisError("Claude вернул ошибку 401")
        return f"Ответ на: {question}", ["Gemini"]


def make_bot(monkeypatch, allowed=(42,)):
    bot = tb.JarvisBot("TOKEN", set(allowed))
    bot.calls = []

    def fake_call(method, **params):
        bot.calls.append((method, params))
        return []

    monkeypatch.setattr(bot, "call", fake_call)
    monkeypatch.setattr(tb, "Jarvis", FakeJarvis)
    return bot


def msg(text, user_id=42, chat_type="private"):
    return {"chat": {"id": 7, "type": chat_type}, "from": {"id": user_id}, "text": text}


def sent_texts(bot):
    return [p["text"] for m, p in bot.calls if m == "sendMessage"]


def test_parse_allowed():
    assert tb.parse_allowed("123, 456 ; abc,") == {123, 456}
    assert tb.parse_allowed(None) == set()


def test_split_message_respects_limit_and_keeps_text():
    text = "\n\n".join(["абзац " * 50] * 10)
    parts = tb.split_message(text, limit=500)
    assert len(parts) > 1 and all(len(p) <= 500 for p in parts)
    assert "".join(parts).replace(" ", "").replace("\n", "") == text.replace(" ", "").replace("\n", "")
    assert tb.split_message("коротко") == ["коротко"]
    assert all(len(p) <= 100 for p in tb.split_message("x" * 350, limit=100))


def test_stranger_gets_id_and_no_jarvis(monkeypatch):
    bot = make_bot(monkeypatch)
    bot.handle(msg("привет", user_id=999))
    assert "999" in sent_texts(bot)[0] and "Доступ закрыт" in sent_texts(bot)[0]
    assert bot.sessions == {}


def test_owner_gets_answer_with_helpers(monkeypatch):
    bot = make_bot(monkeypatch)
    bot.handle(msg("Сколько планет?"))
    assert sent_texts(bot) == ["Ответ на: Сколько планет?\n\n— советовался с: Gemini"]
    assert bot.sessions[7].questions == ["Сколько планет?"]


def test_history_kept_and_reset_by_new(monkeypatch):
    bot = make_bot(monkeypatch)
    bot.handle(msg("раз"))
    bot.handle(msg("два"))
    assert bot.sessions[7].questions == ["раз", "два"]
    bot.handle(msg("/new"))
    assert 7 not in bot.sessions


def test_commands(monkeypatch):
    bot = make_bot(monkeypatch)
    bot.handle(msg("/start"))
    bot.handle(msg("/team@my_jarvis_bot"))
    texts = sent_texts(bot)
    assert "Джарвис" in texts[0] and "Руководитель: Claude" in texts[1]
    assert bot.sessions == {}


def test_jarvis_error_is_reported(monkeypatch):
    bot = make_bot(monkeypatch)
    bot.handle(msg("сломайся"))
    assert sent_texts(bot) == ["⚠️ Claude вернул ошибку 401"]


def test_groups_and_non_text_ignored_or_explained(monkeypatch):
    bot = make_bot(monkeypatch)
    bot.handle(msg("привет", chat_type="group"))
    assert bot.calls == []
    bot.handle({"chat": {"id": 7, "type": "private"}, "from": {"id": 42}, "photo": []})
    assert "только текст" in sent_texts(bot)[0]


def test_startup_without_network_exits_cleanly(monkeypatch, capsys):
    def no_network(*a, **k):
        raise tb.requests.ConnectionError("нет сети")

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", FAKE_TOKEN)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(tb.requests, "post", no_network)
    try:
        tb.main()
    except SystemExit as e:
        assert e.code == 1
    assert "Нет связи с Telegram" in capsys.readouterr().out


def test_starts_without_claude_key(monkeypatch, capsys):
    """Без ключа Claude бот всё равно стартует, чтобы можно было узнать свой ID."""
    started = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", FAKE_TOKEN)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(tb.JarvisBot, "run", lambda self: started.append(True))
    tb.main()
    assert started == [True]
    assert "нет ANTHROPIC_API_KEY" in capsys.readouterr().out


def test_no_claude_key_answer_explains(monkeypatch):
    bot = tb.JarvisBot("TOKEN", {42})
    bot.calls = []
    monkeypatch.setattr(bot, "call", lambda method, **p: bot.calls.append((method, p)) or [])
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for h in tb.HELPERS.values():
        monkeypatch.delenv(h["key_env"], raising=False)
    bot.handle(msg("привет"))
    assert "ANTHROPIC_API_KEY" in sent_texts(bot)[0]


def test_bad_token_reported(monkeypatch):
    class Resp:
        status_code = 401

        def json(self):
            return {"ok": False, "description": "Unauthorized"}

    monkeypatch.setattr(tb.requests, "post", lambda *a, **k: Resp())
    try:
        tb.JarvisBot("bad", set()).call("getMe")
    except tb.TelegramError as e:
        assert "Unauthorized" in str(e)
    else:
        raise AssertionError("ожидалась TelegramError")


FAKE_TOKEN = "8800000000:AAH" + "x" * 32


def clear_bot_env(monkeypatch):
    for k, v in list(tb.os.environ.items()):
        if any(w in tb._norm(k) for w in ("TELEGRAM", "TOKEN", "BOT")) or tb.TOKEN_PATTERN.search(v):
            monkeypatch.delenv(k)


def test_find_token_forgives_name_typos(monkeypatch):
    clear_bot_env(monkeypatch)
    monkeypatch.setenv("telegram_bot_token ", f" '{FAKE_TOKEN}' ")
    assert tb.find_token() == (FAKE_TOKEN, "TELEGRAM_BOT_TOKEN")


def test_find_token_under_any_name(monkeypatch):
    clear_bot_env(monkeypatch)
    monkeypatch.setenv("MY_SECRET", f"токен: {FAKE_TOKEN}")
    assert tb.find_token() == (FAKE_TOKEN, "MY_SECRET")


def test_missing_token_lists_names_not_values(monkeypatch, capsys):
    clear_bot_env(monkeypatch)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("TELEGRAM_TOKN", "not-a-token-value")
    try:
        tb.main()
    except SystemExit as e:
        assert e.code == 1
    out = capsys.readouterr().out
    assert "TELEGRAM_TOKN" in out and "TELEGRAM_BOT_TOKEN" in out
    assert "not-a-token-value" not in out


def test_token_with_spaces_inside_is_repaired(monkeypatch):
    clear_bot_env(monkeypatch)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", FAKE_TOKEN[:20] + " \n" + FAKE_TOKEN[20:])
    assert tb.find_token()[0] == FAKE_TOKEN


def test_whole_botfather_message_pasted(monkeypatch):
    clear_bot_env(monkeypatch)
    message = (
        "You can use this token to access HTTP API:\n"
        f"{FAKE_TOKEN}\n\n"
        "For a description of the Bot API, see this page: https://core.telegram.org/bots/api"
    )
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", message)
    assert tb.find_token() == (FAKE_TOKEN, "TELEGRAM_BOT_TOKEN")
    # переносы строк пропали при вставке в однострочное поле
    assert tb.extract_token(message.replace("\n", "")) == FAKE_TOKEN
    assert tb.extract_token(message.replace("\n", " ")) == FAKE_TOKEN
    # всё склеено вообще без пробелов
    assert tb.extract_token(message.replace(" ", "").replace("\n", "")) == FAKE_TOKEN


def test_describe_value_explains_without_revealing():
    assert tb.describe_value("  ") == "значение пустое"
    d = tb.describe_value("тут мой токен")
    assert "нелатинские" in d and "нет двоеточия" in d and "тут мой токен" not in d
    assert "ссылка" in tb.describe_value("${{shared.TOKEN}}")


def test_bad_value_reported_in_log(monkeypatch, capsys):
    clear_bot_env(monkeypatch)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "секретик")
    try:
        tb.main()
    except SystemExit:
        pass
    out = capsys.readouterr().out
    assert "токена в ней нет" in out and "нелатинские" in out and "секретик" not in out


def test_token_never_printed(monkeypatch, capsys):
    bot = tb.JarvisBot("123:SECRET", {42})
    updates = [{"update_id": 1, "message": msg("привет")}]

    def fake_call(method, **p):
        if method == "getUpdates":
            return updates
        raise tb.requests.ConnectionError(f"https://api.telegram.org/bot123:SECRET/{method} failed")

    monkeypatch.setattr(bot, "call", fake_call)
    monkeypatch.setattr(tb, "Jarvis", FakeJarvis)
    bot.poll_once()
    out = capsys.readouterr().out
    assert "SECRET" not in out and "***" in out


def test_poll_once_moves_offset_and_survives_errors(monkeypatch):
    bot = make_bot(monkeypatch)
    updates = [
        {"update_id": 10, "message": msg("раз")},
        {"update_id": 11, "message": {"broken": True}},
        {"update_id": 12, "edited_message": {}},
    ]
    monkeypatch.setattr(bot, "call", lambda method, **p: updates if method == "getUpdates" else [])
    bot.poll_once()
    assert bot.offset == 13


def voice_msg(duration=3):
    return {"chat": {"id": 7, "type": "private"}, "from": {"id": 42},
            "voice": {"file_id": "F1", "duration": duration, "mime_type": "audio/ogg"}}


def make_voice_bot(monkeypatch, upload=None):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_test")
    bot = make_bot(monkeypatch)
    bot.uploads = []
    monkeypatch.setattr(bot, "download", lambda file_id: b"OggS-question")
    monkeypatch.setattr(tb.voice, "transcribe", lambda audio, **k: "Что у меня на завтра?")
    monkeypatch.setattr(tb.voice, "synthesize",
                        lambda text, output_format=None: f"AUDIO[{output_format or 'opus'}]:{text}".encode())

    def fake_upload(method, files, **params):
        bot.uploads.append((method, files, params))
        if upload:
            upload(files)
        return {}

    monkeypatch.setattr(bot, "upload", fake_upload)
    return bot


def test_voice_without_key_explains(monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    bot = make_bot(monkeypatch)
    bot.handle(voice_msg())
    assert "ELEVENLABS_API_KEY" in sent_texts(bot)[0]
    assert bot.sessions == {}


def test_voice_question_gets_text_and_voice(monkeypatch):
    bot = make_voice_bot(monkeypatch)
    bot.handle(voice_msg())
    assert sent_texts(bot) == [
        "🎙 «Что у меня на завтра?»\n\nОтвет на: Что у меня на завтра?\n\n— советовался с: Gemini"
    ]
    assert bot.sessions[7].spoken is True
    method, files, params = bot.uploads[0]
    assert method == "sendVoice" and params == {"chat_id": 7}
    name, audio, mime = files["voice"]
    assert name.endswith(".ogg") and mime == "audio/ogg"
    assert audio == "AUDIO[opus]:Ответ на: Что у меня на завтра?".encode()  # без «советовался с»


def test_voice_falls_back_to_mp3(monkeypatch):
    def reject_ogg(files):
        if files["voice"][0].endswith(".ogg"):
            raise tb.TelegramError("sendVoice: wrong file")

    bot = make_voice_bot(monkeypatch, upload=reject_ogg)
    bot.handle(voice_msg())
    assert [f["voice"][0] for _, f, _ in bot.uploads] == ["jarvis.ogg", "jarvis.mp3"]
    assert bot.uploads[1][1]["voice"][1].startswith(b"AUDIO[mp3_44100_128]")


def test_voice_tts_error_reported_but_text_delivered(monkeypatch):
    bot = make_voice_bot(monkeypatch)

    def broken(text, output_format=None):
        raise tb.voice.VoiceError("ElevenLabs (Text to Speech) вернул ошибку 401")

    monkeypatch.setattr(tb.voice, "synthesize", broken)
    bot.handle(voice_msg())
    texts = sent_texts(bot)
    assert texts[0].startswith("🎙 «Что у меня на завтра?»") and "401" in texts[1]


def test_text_question_has_no_voice(monkeypatch):
    bot = make_voice_bot(monkeypatch)
    bot.handle(msg("Сколько планет?"))
    assert bot.uploads == [] and bot.sessions[7].spoken is False


def test_long_or_silent_voice(monkeypatch):
    bot = make_voice_bot(monkeypatch)
    bot.handle(voice_msg(duration=tb.MAX_VOICE_SECONDS + 1))
    assert "длиннее" in sent_texts(bot)[0] and bot.sessions == {}
    monkeypatch.setattr(tb.voice, "transcribe", lambda audio, **k: "")
    bot.handle(voice_msg())
    assert "Не расслышал" in sent_texts(bot)[1] and bot.sessions == {}


def test_voice_download_error_hides_token(monkeypatch):
    bot = make_voice_bot(monkeypatch)
    bot.token = "123:SECRET"

    def broken(file_id):
        raise tb.requests.ConnectionError("https://api.telegram.org/file/bot123:SECRET/voice.oga")

    monkeypatch.setattr(bot, "download", broken)
    bot.handle(voice_msg())
    assert "SECRET" not in sent_texts(bot)[0] and "Не смог распознать" in sent_texts(bot)[0]


def test_team_shows_voice_and_calendar(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk")
    monkeypatch.delenv("CALENDAR_ICS_URL", raising=False)
    text = tb.team_text()
    assert "Голос: включён" in text and "Календарь: не подключён" in text
