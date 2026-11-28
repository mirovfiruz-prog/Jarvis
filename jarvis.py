"""
Джарвис — личный ИИ-ассистент.

Claude здесь руководитель команды. Получив вопрос, он решает,
нужна ли помощь, раздаёт задачи помощникам (ChatGPT, Grok, Gemini,
DeepSeek), проверяет их ответы и пишет итоговый ответ сам.

Запуск:  python jarvis.py
"""

import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import requests
from dotenv import load_dotenv

load_dotenv()


def _norm(name):
    """'telegram bot-token ' -> 'TELEGRAMBOTTOKEN' (для сравнения имён)."""
    return re.sub(r"[^A-Z0-9]", "", name.upper())


def env(name, default=""):
    """Читает настройку из окружения и прощает частые ошибки ввода:
    пробелы и другой регистр в имени, кавычки и пробелы вокруг значения,
    «ИМЯ=значение», вставленное целиком в поле значения."""
    value = os.environ.get(name)
    if value is None:
        want = _norm(name)
        value = next((v for k, v in os.environ.items() if _norm(k) == want), None)
    if value is None:
        return default
    value = value.strip().strip("\"'").strip()
    m = re.match(r"^([A-Za-z0-9_ -]+?)\s*=\s*(.+)$", value)
    if m and _norm(m.group(1)) == _norm(name):
        value = m.group(2).strip().strip("\"'").strip()
    return value or default


TIMEOUT = 120  # секунд на один запрос к модели

CLAUDE_URL = "https://api.anthropic.com/v1/messages"
CLAUDE_MODEL = env("CLAUDE_MODEL", "claude-sonnet-5-5")

# Все четыре помощника понимают формат OpenAI Chat Completions,
# поэтому для них хватает одной функции ask_helper().
HELPERS = {
    "chatgpt": {
        "name": "ChatGPT",
        "url": "https://api.openai.com/v1/chat/completions",
        "key_env": "OPENAI_API_KEY",
        "model_env": "OPENAI_MODEL",
        "default_model": "gpt-6.2-sol",
    },
    "grok": {
        "name": "Grok",
        "url": "https://api.x.ai/v1/chat/completions",
        "key_env": "XAI_API_KEY",
        "model_env": "GROK_MODEL",
        "default_model": "grok-4.7",
    },
    "gemini": {
        "name": "Gemini",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "key_env": "GEMINI_API_KEY",
        "model_env": "GEMINI_MODEL",
        "default_model": "gemini-3.8-flash",
    },
    "deepseek": {
        "name": "DeepSeek",
        "url": "https://api.deepseek.com/chat/completions",
        "key_env": "DEEPSEEK_API_KEY",
        "model_env": "DEEPSEEK_MODEL",
        "default_model": "deepseek-flash",
    },
}

PLAN_PROMPT = """Ты — Джарвис, руководитель команды ИИ-помощников.
Доступные помощники: {helpers}.

Реши, нужна ли помощь, чтобы ответить на последнее сообщение пользователя.
- Простой вопрос или разговор — отвечай сам, помощники не нужны.
- Сложный вопрос, где полезно второе мнение, проверка фактов, код
  или идеи с разных сторон — дай 1–3 помощникам конкретные задачи.

Ответь ТОЛЬКО JSON без пояснений, в таком виде:
{{"tasks": [{{"helper": "<id помощника>", "task": "<задача на языке пользователя>"}}]}}
Если помощники не нужны: {{"tasks": []}}"""

ANSWER_PROMPT = """Ты — Джарвис, личный ИИ-ассистент и руководитель команды
ИИ-помощников. Отвечай на языке пользователя, ясно и по делу.
Если тебе показали ответы помощников, проверь их: не доверяй вслепую,
исправь ошибки, отметь, где они расходятся, и дай один итоговый ответ."""


class JarvisError(Exception):
    """Понятная ошибка для пользователя (нет ключа, сбой API и т.п.)."""


def ask_claude(system, messages, max_tokens=2000):
    key = env("ANTHROPIC_API_KEY")
    if not key:
        raise JarvisError("Не задан ANTHROPIC_API_KEY в файле .env")
    try:
        r = requests.post(
            CLAUDE_URL,
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": CLAUDE_MODEL,
                "max_tokens": max_tokens,
                "system": system,
                "messages": messages,
            },
            timeout=TIMEOUT,
        )
    except requests.RequestException as e:
        raise JarvisError(f"Claude недоступен: {e.__class__.__name__}") from e
    if r.status_code != 200:
        raise JarvisError(f"Claude вернул ошибку {r.status_code}: {r.text[:300]}")
    blocks = r.json().get("content", [])
    return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")


def ask_helper(helper_id, task):
    """Спрашивает одного помощника. Ошибку возвращает текстом, а не падает:
    сбой одного помощника не должен ломать весь ответ."""
    h = HELPERS[helper_id]
    model = env(h["model_env"], h["default_model"])
    try:
        r = requests.post(
            h["url"],
            headers={"Authorization": f"Bearer {env(h['key_env'])}"},
            json={"model": model, "messages": [{"role": "user", "content": task}]},
            timeout=TIMEOUT,
        )
        if r.status_code != 200:
            return f"[ошибка {r.status_code}: {r.text[:200]}]"
        return r.json()["choices"][0]["message"]["content"]
    except (requests.RequestException, KeyError, IndexError, ValueError) as e:
        return f"[ошибка: {e.__class__.__name__}]"


def available_helpers():
    """Помощники, для которых в .env есть API-ключ."""
    return [hid for hid, h in HELPERS.items() if env(h["key_env"])]


def parse_plan(text, allowed):
    """Достаёт из ответа Claude список задач. Неизвестных помощников
    и мусор отбрасывает; при любой ошибке — пустой план."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    tasks = []
    for item in data.get("tasks", []) if isinstance(data, dict) else []:
        if not isinstance(item, dict):
            continue
        hid = str(item.get("helper", "")).lower()
        task = str(item.get("task", "")).strip()
        if hid in allowed and task and hid not in [t[0] for t in tasks]:
            tasks.append((hid, task))
    return tasks


class Jarvis:
    def __init__(self):
        self.history = []  # переписка с пользователем (для памяти в рамках сессии)

    def ask(self, question):
        """Возвращает (итоговый ответ, список задействованных помощников)."""
        helpers = available_helpers()
        ask_everyone = question.lower().startswith("@все")
        if ask_everyone:
            question = question[4:].strip() or question

        messages = self.history + [{"role": "user", "content": question}]

        if not helpers:
            tasks = []
        elif ask_everyone:
            tasks = [(hid, question) for hid in helpers]
        else:
            names = ", ".join(f"{hid} ({HELPERS[hid]['name']})" for hid in helpers)
            plan = ask_claude(PLAN_PROMPT.format(helpers=names), messages, max_tokens=800)
            tasks = parse_plan(plan, helpers)

        if tasks:
            with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
                answers = list(pool.map(lambda t: ask_helper(*t), tasks))
            report = "\n\n".join(
                f"### {HELPERS[hid]['name']}\nЗадача: {task}\nОтвет:\n{ans}"
                for (hid, task), ans in zip(tasks, answers)
            )
            final_messages = self.history + [{
                "role": "user",
                "content": f"{question}\n\n---\nОтветы помощников (пользователь их не видит):\n\n{report}",
            }]
        else:
            final_messages = messages

        answer = ask_claude(ANSWER_PROMPT, final_messages)
        self.history += [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ]
        self.history = self.history[-20:]  # последние 10 обменов, чтобы не раздувать запрос
        return answer, [HELPERS[hid]["name"] for hid, _ in tasks]


def main():
    if not env("ANTHROPIC_API_KEY"):
        print("Нет ключа Claude. Скопируйте .env.example в .env и впишите ANTHROPIC_API_KEY.")
        print("Ключ можно получить на https://console.anthropic.com")
        sys.exit(1)

    team = ", ".join(HELPERS[h]["name"] for h in available_helpers()) or "пока никого"
    print(f"Джарвис на связи. Руководитель: Claude ({CLAUDE_MODEL}). Помощники: {team}.")
    print("Напишите вопрос. «@все вопрос» — спросить всех помощников. «выход» — завершить.\n")

    jarvis = Jarvis()
    while True:
        try:
            question = input("Вы: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not question:
            continue
        if question.lower() in {"выход", "exit", "quit"}:
            break
        try:
            answer, used = jarvis.ask(question)
        except JarvisError as e:
            print(f"\n⚠️  {e}\n")
            continue
        if used:
            print(f"(советовался с: {', '.join(used)})")
        print(f"\nДжарвис: {answer}\n")
    print("До встречи!")


if __name__ == "__main__":
    main()
