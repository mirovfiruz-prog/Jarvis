"""
Telegram-бот для Джарвиса: пишите ему с телефона.

Бот отвечает только тем, чей Telegram ID указан в TELEGRAM_ALLOWED_IDS,
чтобы чужие люди не тратили ваши деньги на API.

Запуск:  python telegram_bot.py
"""

import os
import re
import sys
import threading
import time

import requests
from dotenv import load_dotenv

import voice
from jarvis import (CLAUDE_MODEL, HELPERS, Jarvis, JarvisError, _norm, available_helpers,
                    calendar_enabled, env)

load_dotenv()

API_URL = "https://api.telegram.org/bot{token}/{method}"
FILE_URL = "https://api.telegram.org/file/bot{token}/{path}"
MAX_LEN = 4000          # лимит Telegram — 4096 символов, оставляем запас
POLL_TIMEOUT = 50       # секунд ждём новых сообщений за один запрос
MAX_VOICE_SECONDS = 300  # голосовые длиннее 5 минут не распознаём, чтобы беречь кредиты

WELCOME = (
    "Привет! Я Джарвис 🤖\n\n"
    "Пишите любой вопрос или отправьте голосовое 🎙 — на голосовое отвечу голосом. "
    "Claude руководит командой и, если нужно, "
    "советуется с ChatGPT, Grok, Gemini и DeepSeek.\n\n"
    "Команды:\n"
    "/new — начать разговор заново\n"
    "/team — кто сейчас в команде\n"
    "@все вопрос — спросить всех помощников сразу"
)


class TelegramError(Exception):
    pass


def parse_allowed(raw):
    """'123, 456' -> {123, 456}. Всё, что не число, пропускаем."""
    ids = set()
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            ids.add(int(part))
    return ids


def split_message(text, limit=MAX_LEN):
    """Режет длинный ответ на части не длиннее limit,
    стараясь резать по абзацам и строкам, а не посреди слова."""
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n\n", 0, limit)
        if cut <= 0:
            cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            cut = text.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts or [""]


def team_text():
    team = [HELPERS[h]["name"] for h in available_helpers()]
    helpers = ", ".join(team) if team else "пока никого (добавьте ключи в .env)"
    extras = [
        "Голос: " + ("включён 🎙" if voice.enabled() else "выключен (нет ELEVENLABS_API_KEY)"),
        "Календарь: " + ("только чтение 📅" if calendar_enabled() else "не подключён (нет CALENDAR_ICS_URL)"),
    ]
    return f"Руководитель: Claude ({CLAUDE_MODEL})\nПомощники: {helpers}\n" + "\n".join(extras)


class JarvisBot:
    def __init__(self, token, allowed_ids):
        self.token = token
        self.allowed = allowed_ids
        self.sessions = {}  # chat_id -> Jarvis (у каждого чата своя история)
        self.offset = 0

    def safe(self, text):
        """Убирает токен из текста ошибки, чтобы он не попал в логи."""
        text = str(text)
        return text.replace(self.token, "***") if self.token else text

    def call(self, method, **params):
        r = requests.post(
            API_URL.format(token=self.token, method=method),
            json=params,
            timeout=POLL_TIMEOUT + 10,
        )
        try:
            data = r.json()
        except ValueError:
            raise TelegramError(f"{method}: непонятный ответ ({r.status_code})")
        if not data.get("ok"):
            raise TelegramError(f"{method}: {data.get('description', r.status_code)}")
        return data["result"]

    def send(self, chat_id, text):
        for part in split_message(text):
            self.call("sendMessage", chat_id=chat_id, text=part)

    def upload(self, method, files, **params):
        """Отправка файла (голосового) — multipart, а не JSON."""
        r = requests.post(
            API_URL.format(token=self.token, method=method),
            data=params, files=files, timeout=POLL_TIMEOUT + 10,
        )
        try:
            data = r.json()
        except ValueError:
            raise TelegramError(f"{method}: непонятный ответ ({r.status_code})")
        if not data.get("ok"):
            raise TelegramError(f"{method}: {data.get('description', r.status_code)}")
        return data["result"]

    def download(self, file_id):
        info = self.call("getFile", file_id=file_id)
        r = requests.get(FILE_URL.format(token=self.token, path=info["file_path"]), timeout=60)
        if r.status_code != 200:
            raise TelegramError(f"не удалось скачать файл ({r.status_code})")
        return r.content

    def send_voice(self, chat_id, answer):
        """Озвучивает ответ и отправляет голосовым. Сначала OGG/Opus
        (как обычные голосовые Telegram), если не вышло — MP3."""
        text = voice.speech_text(answer)
        if not text:
            return
        try:
            audio = voice.synthesize(text)
            self.upload("sendVoice", {"voice": ("jarvis.ogg", audio, "audio/ogg")}, chat_id=chat_id)
        except TelegramError:
            audio = voice.synthesize(text, output_format=voice.FALLBACK_FORMAT)
            self.upload("sendVoice", {"voice": ("jarvis.mp3", audio, "audio/mpeg")}, chat_id=chat_id)

    def _keep_typing(self, chat_id, stop, action="typing"):
        """Статус «печатает…» живёт 5 секунд, поэтому обновляем его,
        пока Джарвис думает."""
        while not stop.is_set():
            try:
                self.call("sendChatAction", chat_id=chat_id, action=action)
            except Exception:
                pass
            stop.wait(4)

    def _busy(self, chat_id, action="typing"):
        stop = threading.Event()
        threading.Thread(target=self._keep_typing, args=(chat_id, stop, action), daemon=True).start()
        return stop

    def hear(self, chat_id, media):
        """Голосовое -> текст. При проблеме сам пишет пользователю и возвращает ''."""
        if not voice.enabled():
            self.send(chat_id, (
                "🎙 Чтобы я понимал голосовые, добавьте ключ ElevenLabs: переменная "
                "ELEVENLABS_API_KEY в Variables на Railway. Пока пишите текстом ✍️"
            ))
            return ""
        if (media.get("duration") or 0) > MAX_VOICE_SECONDS:
            self.send(chat_id, f"🎙 Голосовое длиннее {MAX_VOICE_SECONDS // 60} минут — "
                               "разбейте, пожалуйста, на части.")
            return ""
        stop = self._busy(chat_id)
        try:
            audio = self.download(media["file_id"])
            text = voice.transcribe(audio, mime=media.get("mime_type") or "audio/ogg")
        except (voice.VoiceError, TelegramError, requests.RequestException, KeyError) as e:
            self.send(chat_id, f"⚠️ Не смог распознать голосовое: {self.safe(e)}")
            return ""
        finally:
            stop.set()
        if not text:
            self.send(chat_id, "🎙 Не расслышал. Повторите, пожалуйста, или напишите текстом.")
        return text

    def handle(self, message):
        chat = message.get("chat", {})
        if chat.get("type") != "private":
            return  # в группах не работаем
        chat_id = chat["id"]
        user_id = message.get("from", {}).get("id")
        text = (message.get("text") or "").strip()

        if user_id not in self.allowed:
            self.send(chat_id, (
                "⛔ Доступ закрыт.\n"
                f"Ваш Telegram ID: {user_id}\n"
                "Если это ваш бот, впишите этот номер в TELEGRAM_ALLOWED_IDS "
                "в файле .env и перезапустите бота."
            ))
            return

        media = message.get("voice") or message.get("audio")
        if not text and media:
            text = self.hear(chat_id, media)
            if text:
                self.answer(chat_id, text, spoken=True)
            return

        if not text:
            self.send(chat_id, "Пока я понимаю только текст и голосовые 🎙")
            return
        command = text.split()[0].split("@")[0].lower()
        if command == "/start":
            self.send(chat_id, WELCOME)
            return
        if command == "/new":
            self.sessions.pop(chat_id, None)
            self.send(chat_id, "Начинаем с чистого листа 🧹")
            return
        if command == "/team":
            self.send(chat_id, team_text())
            return

        self.answer(chat_id, text)

    def answer(self, chat_id, text, spoken=False):
        """Спрашивает Джарвиса и отправляет ответ. На голосовой вопрос —
        ещё и голосом."""
        jarvis = self.sessions.setdefault(chat_id, Jarvis())
        stop = self._busy(chat_id)
        failed = False
        try:
            answer, used = jarvis.ask(text, spoken=spoken)
        except JarvisError as e:
            answer, used, failed = f"⚠️ {e}", [], True
        finally:
            stop.set()
        shown = f"🎙 «{text}»\n\n{answer}" if spoken else answer
        if used:
            shown += f"\n\n— советовался с: {', '.join(used)}"
        self.send(chat_id, shown)
        if spoken and not failed:
            stop = self._busy(chat_id, "record_voice")
            try:
                self.send_voice(chat_id, answer)
            except (voice.VoiceError, TelegramError, requests.RequestException) as e:
                self.send(chat_id, f"🔇 Не получилось озвучить ответ: {self.safe(e)}")
            finally:
                stop.set()

    def poll_once(self):
        updates = self.call(
            "getUpdates", offset=self.offset, timeout=POLL_TIMEOUT,
            allowed_updates=["message"],
        )
        for update in updates:
            self.offset = update["update_id"] + 1
            if "message" in update:
                try:
                    self.handle(update["message"])
                except Exception as e:  # одно сообщение не должно ронять бота
                    print(f"Ошибка при обработке сообщения: {e.__class__.__name__}: {self.safe(e)}")

    def run(self):
        me = self.call("getMe")
        print(f"Бот @{me['username']} запущен. {team_text()}")
        if not self.allowed:
            print("TELEGRAM_ALLOWED_IDS пуст: напишите боту, он пришлёт ваш ID.")
        print("Остановить: Ctrl+C")
        delay = 1
        while True:
            try:
                self.poll_once()
                delay = 1
            except KeyboardInterrupt:
                raise
            except Exception as e:  # нет интернета, сбой Telegram и т.п.
                print(f"Связь с Telegram потеряна ({e.__class__.__name__}), повтор через {delay} с")
                time.sleep(delay)
                delay = min(delay * 2, 60)


TOKEN_PATTERN = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")
TOKEN_EXACT = re.compile(r"\d{6,}:[A-Za-z0-9_-]{35}")  # секретная часть токена — 35 символов


def extract_token(raw):
    """Достаёт токен из текста: хоть из всего сообщения BotFather,
    хоть из токена, разорванного пробелом или переносом строки."""
    raw = raw or ""
    # Сначала ровно 35 символов: так к токену не прилипнет следующее слово,
    # если переносы строк при вставке пропали («...7kFor a description»).
    for text in (raw, re.sub(r"\s+", "", raw)):
        m = TOKEN_EXACT.search(text)
        if m:
            return m.group(0)
    m = TOKEN_PATTERN.search(raw)  # на случай, если Telegram изменит длину
    return m.group(0) if m else ""


def find_token():
    """Ищет токен бота. Возвращает (токен, имя переменной).
    Сначала по правильному имени (с прощением опечаток), затем — любую
    переменную, значение которой похоже на токен Telegram."""
    token = extract_token(env("TELEGRAM_BOT_TOKEN"))
    if token:
        return token, "TELEGRAM_BOT_TOKEN"
    for name, raw in sorted(os.environ.items()):
        token = extract_token(raw)
        if token:
            return token, name
    return "", ""


def describe_value(raw):
    """Описывает, что не так со значением, НЕ раскрывая его."""
    text = (raw or "").strip()
    if not text:
        return "значение пустое"
    notes = [f"длина {len(text)} символов (у токена обычно около 46)"]
    if ":" not in text:
        notes.append("нет двоеточия (в токене оно есть после цифр)")
    if re.search(r"[^\x00-\x7f]", text):
        notes.append("есть русские или другие нелатинские символы — токен нужно вставлять копированием")
    if re.search(r"\s", text):
        notes.append("внутри есть пробелы или переносы строк")
    if text.startswith("${{"):
        notes.append("это ссылка ${{…}}, а нужен сам токен")
    return "; ".join(notes)


def similar_env_names():
    """Имена (без значений!) переменных, похожих на настройки бота."""
    return sorted(k for k in os.environ if any(w in _norm(k) for w in ("TELEGRAM", "TOKEN", "BOT")))


def main():
    # Сразу выводить строки в лог (важно на сервере, например в Railway)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    token, source = find_token()
    if not token:
        print("Нет TELEGRAM_BOT_TOKEN. Создайте бота у @BotFather и впишите токен в .env "
              "(или в Variables на сервере).")
        names = similar_env_names()
        exact = next((k for k in os.environ if _norm(k) == "TELEGRAMBOTTOKEN"), None)
        if exact is not None:
            print(f"Переменная {exact} есть, но токена в ней нет: {describe_value(os.environ[exact])}.")
        if names:
            print(f"Вижу похожие переменные: {', '.join(names)}. "
                  "Проверьте имя и что в значении есть сам токен.")
        else:
            print("Похожих переменных не вижу совсем: возможно, изменения в Variables "
                  "ещё не применены (кнопка Deploy).")
        sys.exit(1)
    if source != "TELEGRAM_BOT_TOKEN":
        print(f"Токен найден в переменной «{source}». Работаю, но лучше назвать её TELEGRAM_BOT_TOKEN.")
    if not env("ANTHROPIC_API_KEY"):
        # Бот всё равно запустится: можно узнать свой ID и проверить связь.
        # На вопросы он ответит, что ключа Claude пока нет.
        print("Внимание: нет ANTHROPIC_API_KEY — Джарвис не сможет отвечать. "
              "Ключ: https://console.anthropic.com")
    bot = JarvisBot(token, parse_allowed(env("TELEGRAM_ALLOWED_IDS")))
    try:
        bot.run()
    except KeyboardInterrupt:
        print("\nБот остановлен.")
    except TelegramError as e:
        print(f"Telegram отказал: {e}. Проверьте TELEGRAM_BOT_TOKEN.")
        sys.exit(1)
    except requests.RequestException as e:
        print(f"Нет связи с Telegram ({e.__class__.__name__}). Проверьте интернет и запустите снова.")
        sys.exit(1)


if __name__ == "__main__":
    main()
