"""Тесты без интернета: все обращения к API подменяются."""

import jarvis


def set_keys(monkeypatch, *helper_ids):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    for hid, h in jarvis.HELPERS.items():
        if hid in helper_ids:
            monkeypatch.setenv(h["key_env"], "test")
        else:
            monkeypatch.delenv(h["key_env"], raising=False)


def test_env_forgives_typos(monkeypatch):
    for k in list(jarvis.os.environ):
        if "ANTHROPIC" in k.upper():
            monkeypatch.delenv(k)
    monkeypatch.setenv("anthropic_api_key ", '  "sk-123"  ')
    assert jarvis.env("ANTHROPIC_API_KEY") == "sk-123"
    monkeypatch.delenv("anthropic_api_key ")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY=sk-456")
    assert jarvis.env("ANTHROPIC_API_KEY") == "sk-456"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "   ")
    assert jarvis.env("ANTHROPIC_API_KEY", "нет") == "нет"


def test_available_helpers_depends_on_keys(monkeypatch):
    set_keys(monkeypatch, "gemini", "deepseek")
    assert jarvis.available_helpers() == ["gemini", "deepseek"]


def test_parse_plan_extracts_json_and_filters():
    text = 'Вот план: {"tasks": [{"helper": "Gemini", "task": "проверь факт"},' \
           ' {"helper": "unknown", "task": "x"}, {"helper": "gemini", "task": "дубль"}]}'
    assert jarvis.parse_plan(text, ["gemini", "grok"]) == [("gemini", "проверь факт")]


def test_parse_plan_garbage_gives_empty():
    assert jarvis.parse_plan("никакого json", ["gemini"]) == []
    assert jarvis.parse_plan("{сломанный json}", ["gemini"]) == []
    assert jarvis.parse_plan('{"tasks": "не список"}', ["gemini"]) == []


def test_no_helpers_claude_answers_alone(monkeypatch):
    set_keys(monkeypatch)
    calls = []
    monkeypatch.setattr(jarvis, "ask_claude", lambda s, m, max_tokens=2000, tools=None: calls.append(m) or "Привет!")
    answer, used = jarvis.Jarvis().ask("Привет")
    assert answer == "Привет!" and used == []
    assert len(calls) == 1  # без помощников план не нужен


def test_full_flow_with_helpers(monkeypatch):
    set_keys(monkeypatch, "chatgpt", "deepseek")
    replies = iter([
        '{"tasks": [{"helper": "deepseek", "task": "посчитай 2+2"}]}',
        "Итог: 4",
    ])
    seen = []

    def fake_claude(system, messages, max_tokens=2000, tools=None):
        seen.append(messages[-1]["content"])
        return next(replies)

    monkeypatch.setattr(jarvis, "ask_claude", fake_claude)
    monkeypatch.setattr(jarvis, "ask_helper", lambda hid, task: f"{hid} говорит 4")

    bot = jarvis.Jarvis()
    answer, used = bot.ask("Сколько будет 2+2?")
    assert answer == "Итог: 4"
    assert used == ["DeepSeek"]
    assert "deepseek говорит 4" in seen[1]  # ответ помощника дошёл до Claude
    assert bot.history[-1] == {"role": "assistant", "content": "Итог: 4"}


def test_ask_everyone_skips_planning(monkeypatch):
    set_keys(monkeypatch, "grok", "gemini")
    calls = []
    monkeypatch.setattr(jarvis, "ask_claude", lambda s, m, max_tokens=2000, tools=None: calls.append(s) or "ok")
    monkeypatch.setattr(jarvis, "ask_helper", lambda hid, task: "ответ")
    _, used = jarvis.Jarvis().ask("@все какая погода на Марсе?")
    assert used == ["Grok", "Gemini"]
    assert len(calls) == 1 and calls[0].startswith(jarvis.ANSWER_PROMPT)  # только итоговый вызов, без плана


def test_helper_error_does_not_crash(monkeypatch):
    set_keys(monkeypatch, "grok")

    class FakeResponse:
        status_code = 401
        text = "invalid key"

    monkeypatch.setattr(jarvis.requests, "post", lambda *a, **k: FakeResponse())
    assert jarvis.ask_helper("grok", "тест").startswith("[ошибка 401")


def test_missing_claude_key_raises(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    try:
        jarvis.ask_claude("s", [])
    except jarvis.JarvisError as e:
        assert "ANTHROPIC_API_KEY" in str(e)
    else:
        raise AssertionError("ожидалась JarvisError")


def test_system_prompt_has_date_sir_and_spoken(monkeypatch):
    set_keys(monkeypatch)
    monkeypatch.delenv("CALENDAR_ICS_URL", raising=False)
    monkeypatch.delenv("JARVIS_SIR", raising=False)
    seen = []
    monkeypatch.setattr(jarvis, "ask_claude",
                        lambda s, m, max_tokens=2000, tools=None: seen.append((s, tools)) or "ok")
    jarvis.Jarvis().ask("Привет", spoken=True)
    system, tools = seen[0]
    assert "Сейчас " in system and "Asia/Dushanbe" in system
    assert jarvis.SIR_PROMPT in system and jarvis.SPOKEN_PROMPT in system
    assert jarvis.CALENDAR_PROMPT not in system and tools is None  # календарь не подключён

    monkeypatch.setenv("JARVIS_SIR", "0")
    seen.clear()
    jarvis.Jarvis().ask("Привет")
    assert jarvis.SIR_PROMPT not in seen[0][0] and jarvis.SPOKEN_PROMPT not in seen[0][0]


def test_calendar_tool_loop(monkeypatch):
    set_keys(monkeypatch)
    monkeypatch.setenv("CALENDAR_ICS_URL", "https://example.com/secret.ics")
    bodies = []
    replies = iter([
        {"content": [
            {"type": "text", "text": "Смотрю календарь"},
            {"type": "tool_use", "id": "t1", "name": "calendar_events",
             "input": {"date_from": "2026-11-29", "days": 1}},
        ], "stop_reason": "tool_use"},
        {"content": [{"type": "text", "text": "Завтра в 9:00 встреча с Али, сэр."}], "stop_reason": "end_turn"},
    ])

    def fake_request(key, body):
        bodies.append(body)
        return next(replies)

    asked = []
    monkeypatch.setattr(jarvis, "_claude_request", fake_request)
    monkeypatch.setattr(jarvis.calendar_ics, "read_events",
                        lambda url, d, days, tz: asked.append((url, d, days)) or "09:00–10:00  Встреча с Али")

    bot = jarvis.Jarvis()
    answer, used = bot.ask("Что у меня на завтра?")
    assert answer == "Завтра в 9:00 встреча с Али, сэр."
    assert asked == [("https://example.com/secret.ics", "2026-11-29", 1)]
    assert bodies[0]["tools"][0]["name"] == "calendar_events"
    assert jarvis.CALENDAR_PROMPT in bodies[0]["system"]
    result = bodies[1]["messages"][-1]["content"][0]
    assert result == {"type": "tool_result", "tool_use_id": "t1",
                      "content": "09:00–10:00  Встреча с Али", "is_error": False}
    # в историю попадает только текст, без служебных блоков
    assert bot.history == [{"role": "user", "content": "Что у меня на завтра?"},
                           {"role": "assistant", "content": answer}]


def test_tool_rounds_are_limited(monkeypatch):
    set_keys(monkeypatch)
    bodies = []
    loop = {"content": [{"type": "tool_use", "id": "t", "name": "calendar_events", "input": {}}]}
    final = {"content": [{"type": "text", "text": "Готово"}]}

    def fake_request(key, body):
        bodies.append(body)
        return final if body.get("tool_choice") == {"type": "none"} else loop

    monkeypatch.setattr(jarvis, "_claude_request", fake_request)
    monkeypatch.setattr(jarvis, "run_tool", lambda name, args: ("ничего", False))
    assert jarvis.ask_claude("s", [{"role": "user", "content": "?"}], tools=[jarvis.CALENDAR_TOOL]) == "Готово"
    assert len(bodies) == jarvis.MAX_TOOL_ROUNDS + 1


def test_calendar_error_goes_back_to_claude(monkeypatch):
    monkeypatch.setenv("CALENDAR_ICS_URL", "https://example.com/x.ics")

    def broken(*a):
        raise jarvis.calendar_ics.CalendarError("календарь не открылся (ошибка 404)")

    monkeypatch.setattr(jarvis.calendar_ics, "read_events", broken)
    text, is_error = jarvis.run_tool("calendar_events", {"date_from": "2026-11-29"})
    assert is_error and "404" in text
    assert jarvis.run_tool("delete_everything", {})[1] is True
