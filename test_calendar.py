"""Тесты календаря без интернета: ICS подаётся строкой."""

from datetime import datetime, timedelta

import calendar_ics as cal

TZ = cal.get_zone("Asia/Dushanbe")

ICS = "\r\n".join([
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "X-WR-TIMEZONE:Asia/Dushanbe",
    "BEGIN:VTIMEZONE",
    "TZID:Asia/Dushanbe",
    "BEGIN:STANDARD",
    "DTSTART:19700101T000000",
    "TZOFFSETFROM:+0500",
    "TZOFFSETTO:+0500",
    "END:STANDARD",
    "END:VTIMEZONE",
    # обычная встреча, длинное описание перенесено на вторую строку
    "BEGIN:VEVENT",
    "UID:meet-1",
    "DTSTART;TZID=Asia/Dushanbe:20261129T090000",
    "DTEND;TZID=Asia/Dushanbe:20261129T100000",
    "SUMMARY:Встреча с Али",
    "LOCATION:Офис\\, 3 этаж",
    "DESCRIPTION:Обсудить план\\nи бюджет на дек",
    " абрь",
    "BEGIN:VALARM",
    "DESCRIPTION:Напоминание",
    "ACTION:DISPLAY",
    "END:VALARM",
    "END:VEVENT",
    # время в UTC: 12:00Z = 17:00 в Душанбе
    "BEGIN:VEVENT",
    "UID:call-1",
    "DTSTART:20261129T120000Z",
    "DURATION:PT30M",
    "SUMMARY:Созвон",
    "END:VEVENT",
    # на весь день
    "BEGIN:VEVENT",
    "UID:bday",
    "DTSTART;VALUE=DATE:20261130",
    "DTEND;VALUE=DATE:20261201",
    "SUMMARY:День рождения мамы",
    "END:VEVENT",
    # каждый понедельник; 16.11 отменён, 23.11 перенесён на 15:00
    "BEGIN:VEVENT",
    "UID:weekly",
    "DTSTART;TZID=Asia/Dushanbe:20261102T100000",
    "DTEND;TZID=Asia/Dushanbe:20261102T103000",
    "RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20261231T235959Z",
    "EXDATE;TZID=Asia/Dushanbe:20261116T100000",
    "SUMMARY:Планёрка",
    "END:VEVENT",
    "BEGIN:VEVENT",
    "UID:weekly",
    "RECURRENCE-ID;TZID=Asia/Dushanbe:20261123T100000",
    "DTSTART;TZID=Asia/Dushanbe:20261123T150000",
    "DTEND;TZID=Asia/Dushanbe:20261123T153000",
    "SUMMARY:Планёрка (перенесли)",
    "END:VEVENT",
    # каждый день на весь день, UNTIL — просто дата
    "BEGIN:VEVENT",
    "UID:daily",
    "DTSTART;VALUE=DATE:20261128",
    "DTEND;VALUE=DATE:20261129",
    "RRULE:FREQ=DAILY;UNTIL=20261130",
    "SUMMARY:Марафон английского",
    "END:VEVENT",
    # отменено — не показываем
    "BEGIN:VEVENT",
    "UID:gone",
    "DTSTART;TZID=Asia/Dushanbe:20261129T110000",
    "DTEND;TZID=Asia/Dushanbe:20261129T120000",
    "STATUS:CANCELLED",
    "SUMMARY:Отменённая встреча",
    "END:VEVENT",
    # кривое событие не должно ломать остальные
    "BEGIN:VEVENT",
    "UID:broken",
    "DTSTART:сломано",
    "SUMMARY:Кривое",
    "END:VEVENT",
    "END:VCALENDAR",
])


def window(day, days=1):
    start = datetime(2026, 11, day, tzinfo=TZ)
    return start, start + timedelta(days=days)


def titles(events):
    return [e["summary"] for e in events]


def test_parse_calendar_reads_events_and_timezone():
    events, tz = cal.parse_calendar(ICS)
    assert tz == "Asia/Dushanbe"
    assert len(events) == 8
    meet = events[0]
    # описание из VALARM не затирает описание события
    assert cal.unescape(cal.first(meet, "DESCRIPTION")) == "Обсудить план\nи бюджет на декабрь"
    assert cal.unescape(cal.first(meet, "LOCATION")) == "Офис, 3 этаж"


def test_one_day_with_utc_and_cancelled():
    events = cal.occurrences(ICS, *window(29), TZ)
    assert titles(events) == ["Марафон английского", "Встреча с Али", "Созвон"]  # весь день — первым
    call = events[2]
    assert call["start"].astimezone(TZ).hour == 17  # 12:00 UTC = 17:00 Душанбе
    assert call["end"] - call["start"] == timedelta(minutes=30)


def test_weekly_with_exdate_and_moved_occurrence():
    events = [e for e in cal.occurrences(ICS, *window(2, 29), TZ) if e["summary"].startswith("Планёрка")]
    starts = [(e["start"].astimezone(TZ).day, e["start"].astimezone(TZ).hour) for e in events]
    assert starts == [(2, 10), (9, 10), (23, 15), (30, 10)]  # 16-го нет, 23-го в 15:00


def test_daily_all_day_with_date_until():
    events = [e for e in cal.occurrences(ICS, *window(27, 10), TZ) if e["summary"] == "Марафон английского"]
    assert [e["start"].day for e in events] == [28, 29, 30]
    assert all(e["all_day"] for e in events)


def test_read_events_text(monkeypatch):
    monkeypatch.setattr(cal, "fetch", lambda url: ICS)
    text = cal.read_events("https://example.com/secret.ics", "2026-11-29", 2, "Asia/Dushanbe")
    assert "Вс 29.11.2026" in text and "Пн 30.11.2026" in text
    assert "09:00–10:00  Встреча с Али (место: Офис, 3 этаж) — Обсудить план и бюджет на декабрь" in text
    assert "17:00–17:30  Созвон" in text
    assert "весь день  День рождения мамы" in text
    assert "Отменённая" not in text and "Кривое" not in text


def test_read_events_empty_and_limits(monkeypatch):
    monkeypatch.setattr(cal, "fetch", lambda url: ICS)
    assert "событий нет" in cal.read_events("u", "2025-01-01", 1, "Asia/Dushanbe")
    # кривая дата и огромный период не ломают
    text = cal.read_events("u", "завтра", 999, "Asia/Dushanbe")
    assert text.startswith("Часовой пояс: Asia/Dushanbe")


def test_multiday_all_day_shown_once():
    ics = ICS.replace("DTEND;VALUE=DATE:20261201", "DTEND;VALUE=DATE:20261203")
    events = [e for e in cal.occurrences(ics, *window(30, 3), TZ) if "мамы" in e["summary"]]
    assert len(events) == 1
    text = cal.format_events(events, datetime(2026, 11, 30).date(), 3, TZ)
    assert "весь день, до 02.12" in text


def test_split_urls_and_webcal():
    assert cal.split_urls(" webcal://p01-caldav.icloud.com/x , https://a/b.ics\nhttps://c ") == [
        "https://p01-caldav.icloud.com/x", "https://a/b.ics", "https://c",
    ]
    assert cal.split_urls("") == []


def test_fetch_error_never_shows_secret_url(monkeypatch):
    secret = "https://calendar.google.com/calendar/ical/me/private-SECRET123/basic.ics"
    cal._cache.clear()

    def boom(url, **k):
        raise cal.requests.ConnectionError(f"failed {url}")

    monkeypatch.setattr(cal.requests, "get", boom)
    try:
        cal.read_events(secret, "2026-11-29", 1, "UTC")
    except cal.CalendarError as e:
        assert "SECRET123" not in str(e) and "ConnectionError" in str(e)
    else:
        raise AssertionError("ожидалась CalendarError")


def test_fetch_checks_status_and_content(monkeypatch):
    cal._cache.clear()

    class Resp:
        def __init__(self, code, text):
            self.status_code, self.text, self.encoding = code, text, None

    monkeypatch.setattr(cal.requests, "get", lambda url, **k: Resp(404, ""))
    try:
        cal.fetch("https://x/1")
    except cal.CalendarError as e:
        assert "404" in str(e) and "CALENDAR_ICS_URL" in str(e)
    monkeypatch.setattr(cal.requests, "get", lambda url, **k: Resp(200, "<html>вход</html>"))
    try:
        cal.fetch("https://x/2")
    except cal.CalendarError as e:
        assert "не календарь" in str(e)
    monkeypatch.setattr(cal.requests, "get", lambda url, **k: Resp(200, ICS))
    assert cal.fetch("https://x/3") == ICS
    monkeypatch.setattr(cal.requests, "get", lambda url, **k: Resp(500, ""))
    assert cal.fetch("https://x/3") == ICS  # из кэша, повторно не скачиваем


def test_bad_timezone_falls_back():
    assert cal.get_zone("Нет/Такого").key == "UTC"
    assert cal.get_zone("Asia/Dushanbe").key == "Asia/Dushanbe"
