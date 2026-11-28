# Джарвис 🤖

Личный ИИ-ассистент, в котором **Claude — руководитель команды**, а ChatGPT, Grok, Gemini и DeepSeek работают у него помощниками.

*Personal AI assistant: Claude coordinates ChatGPT, Grok, Gemini and DeepSeek, checks their answers and replies with one final answer.*

## Как это работает

```
Вы ──► Claude (руководитель)
          │  решает: ответить самому или позвать помощников
          ├──► ChatGPT ─┐
          ├──► Grok     ├─ работают параллельно
          ├──► Gemini   │
          └──► DeepSeek ┘
          │
          ◄── Claude проверяет ответы, исправляет ошибки,
              отмечает разногласия и пишет итог
```

- На простые вопросы Claude отвечает сам: быстро и дёшево.
- На сложные раздаёт 1–3 помощникам конкретные задачи.
- `@все ваш вопрос` — спросить сразу всех помощников.
- Сбой одного помощника не ломает ответ: Claude работает с тем, что пришло.
- Помощник без ключа просто не участвует. Работает даже с одним Claude.

## Что нужно

1. **Python 3.10+** — https://www.python.org/downloads/
2. **API-ключ Claude** — https://console.anthropic.com
   ⚠️ Подписка Claude Pro **не даёт** API-ключ. API оплачивается отдельно, по факту использования.
3. **Ключи помощников** — по желанию, ссылки в файле `.env.example`.

## Установка и запуск

```bash
git clone https://github.com/mirovfiruz-prog/jarvis.git
cd jarvis
pip install -r requirements.txt
cp .env.example .env      # Windows: copy .env.example .env
# откройте .env и впишите ключи
python jarvis.py
```

Пример:

```
Джарвис на связи. Руководитель: Claude (claude-sonnet-5-5). Помощники: Gemini, DeepSeek.
Вы: Сравни Python и JavaScript для первого языка
(советовался с: Gemini, DeepSeek)

Джарвис: ...
```

## Настройка

Все настройки лежат в `.env`. Модели можно поменять без правки кода:

| Переменная | По умолчанию |
|---|---|
| `CLAUDE_MODEL` | `claude-sonnet-5-5` |
| `OPENAI_MODEL` | `gpt-6.2-sol` |
| `GROK_MODEL` | `grok-4.7` |
| `GEMINI_MODEL` | `gemini-3.8-flash` |
| `DEEPSEEK_MODEL` | `deepseek-flash` |

## Безопасность

- Файл `.env` с ключами **никогда не публикуйте**. Он уже внесён в `.gitignore`.
- Если ключ случайно попал в интернет, сразу удалите его в кабинете провайдера и создайте новый.

## Тесты

```bash
pip install pytest
pytest
```

Тесты работают без интернета и без ключей: все запросы к API подменяются.

## Планы

- [ ] Голосовой ввод и ответ
- [ ] Telegram-бот, чтобы писать Джарвису с телефона
- [ ] Долгая память между сессиями
- [ ] Инструменты: поиск в интернете, календарь, файлы

## Лицензия

[MIT](LICENSE)
