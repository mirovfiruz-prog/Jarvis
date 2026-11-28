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
    monkeypatch.setattr(jarvis, "ask_claude", lambda s, m, max_tokens=2000: calls.append(m) or "Привет!")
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

    def fake_claude(system, messages, max_tokens=2000):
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
    monkeypatch.setattr(jarvis, "ask_claude", lambda s, m, max_tokens=2000: calls.append(s) or "ok")
    monkeypatch.setattr(jarvis, "ask_helper", lambda hid, task: "ответ")
    _, used = jarvis.Jarvis().ask("@все какая погода на Марсе?")
    assert used == ["Grok", "Gemini"]
    assert calls == [jarvis.ANSWER_PROMPT]  # только итоговый вызов, без плана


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
