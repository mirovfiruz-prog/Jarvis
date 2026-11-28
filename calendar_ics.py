"""
Календарь для Джарвиса — только чтение.

Джарвис читает календарь по секретному адресу в формате iCal (.ics).
Такой адрес даёт Google Календарь, iCloud и Outlook. По нему можно
только смотреть события: создать, изменить или удалить что-то через
него невозможно, поэтому Джарвис физически не может навредить календарю.

Понимает повторяющиеся события (RRULE), исключения (EXDATE),
перенесённые встречи (RECURRENCE-ID), события на весь день
и отменённые события.
"""

import re
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from dateutil.rrule import rrulestr

TIMEOUT = 20
CACHE_SECONDS = 300      # не скачиваем календарь чаще раза в 5 минут
MAX_DAYS = 62            # больше двух месяцев за раз не показываем
MAX_EVENTS = 150
WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

_cache = {}  # url -> (время скачивания, текст)


class CalendarError(Exception):
    """Понятная ошибка календаря. Секретный адрес в текст не попадает."""


def get_zone(name, fallback="UTC"):
    """ZoneInfo по имени; непонятное имя — запасной пояс, а не падение."""
    for candidate in (name, fallback, "UTC"):
        try:
            return ZoneInfo(candidate)
        except Exception:
            continue
    return timezone.utc


# ---------- скачивание ----------

def split_urls(raw):
    """Несколько календарей можно перечислить через пробел или запятую."""
    urls = []
    for part in re.split(r"[\s,]+", raw or ""):
        if not part:
            continue
        if part.lower().startswith("webcal://"):  # так iCloud отдаёт ссылку
            part = "https://" + part[len("webcal://"):]
        urls.append(part)
    return urls


def fetch(url):
    cached = _cache.get(url)
    if cached and time.time() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        r = requests.get(url, timeout=TIMEOUT)
    except requests.RequestException as e:
        # str(e) содержит адрес — а он секретный, поэтому только тип ошибки
        raise CalendarError(f"календарь недоступен ({e.__class__.__name__})") from None
    if r.status_code in (401, 403, 404):
        raise CalendarError(
            f"календарь не открылся (ошибка {r.status_code}): проверьте CALENDAR_ICS_URL, "
            "секретный адрес мог смениться"
        )
    if r.status_code != 200:
        raise CalendarError(f"календарь вернул ошибку {r.status_code}")
    r.encoding = "utf-8"
    text = r.text
    if "BEGIN:VCALENDAR" not in text[:2000]:
        raise CalendarError("по адресу CALENDAR_ICS_URL лежит не календарь (нужна ссылка на .ics)")
    _cache[url] = (time.time(), text)
    return text


# ---------- разбор ICS ----------

def unfold(text):
    """Длинные строки в ICS переносятся: продолжение начинается с пробела."""
    lines = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        elif line:
            lines.append(line)
    return lines


def parse_line(line):
    """'DTSTART;TZID=Asia/Dushanbe:20261128T090000' ->
    ('DTSTART', {'TZID': 'Asia/Dushanbe'}, '20261128T090000')"""
    quoted = False
    for i, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch == ":" and not quoted:
            head, value = line[:i], line[i + 1:]
            break
    else:
        return None
    parts = head.split(";")
    params = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.upper()] = v.strip('"')
    return parts[0].upper(), params, value


def unescape(value):
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value)


def parse_calendar(text):
    """Возвращает (список событий, часовой пояс календаря или None).
    Событие — словарь: имя свойства -> список (параметры, значение)."""
    events, stack, current, cal_tz = [], [], None, None
    for line in unfold(text):
        parsed = parse_line(line)
        if not parsed:
            continue
        name, params, value = parsed
        if name == "BEGIN":
            stack.append(value.upper())
            if stack[-1] == "VEVENT":
                current = {}
            continue
        if name == "END":
            if stack and stack[-1] == "VEVENT" and current is not None:
                events.append(current)
                current = None
            if stack:
                stack.pop()
            continue
        if stack == ["VCALENDAR"] and name == "X-WR-TIMEZONE":
            cal_tz = value.strip()
        elif current is not None and stack and stack[-1] == "VEVENT":
            current.setdefault(name, []).append((params, value))
    return events, cal_tz


def parse_dt(value, params, tz):
    """Возвращает (datetime с часовым поясом, это_весь_день)."""
    value = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        d = datetime.strptime(value[:8], "%Y%m%d")
        return d.replace(tzinfo=tz), True
    dt = datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        return dt.replace(tzinfo=timezone.utc), False
    zone = get_zone(params["TZID"], fallback=getattr(tz, "key", "UTC")) if "TZID" in params else tz
    return dt.replace(tzinfo=zone), False


def parse_duration(value):
    m = re.fullmatch(
        r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?",
        value.strip(),
    )
    if not m:
        return timedelta(0)
    sign, w, d, h, mi, s = m.groups()
    delta = timedelta(weeks=int(w or 0), days=int(d or 0), hours=int(h or 0),
                      minutes=int(mi or 0), seconds=int(s or 0))
    return -delta if sign == "-" else delta


def first(event, name, default=""):
    values = event.get(name)
    return values[0][1] if values else default


def fix_until(rule, tz):
    """dateutil требует UNTIL в UTC, если начало события с часовым поясом.
    Переводим UNTIL=20261231 и UNTIL=20261231T100000 в формат ...Z."""
    def repl(m):
        raw = m.group(1)
        if raw.endswith("Z"):
            return m.group(0)
        if len(raw) == 8:  # дата: включительно, до конца дня
            local = datetime.strptime(raw, "%Y%m%d").replace(hour=23, minute=59, second=59, tzinfo=tz)
        else:
            local = datetime.strptime(raw[:15], "%Y%m%dT%H%M%S").replace(tzinfo=tz)
        return "UNTIL=" + local.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return re.sub(r"UNTIL=([0-9TZ]+)", repl, rule, flags=re.IGNORECASE)


def event_info(event, tz):
    start, all_day = parse_dt(first(event, "DTSTART"), event["DTSTART"][0][0], tz)
    if "DTEND" in event:
        end, _ = parse_dt(first(event, "DTEND"), event["DTEND"][0][0], tz)
    elif "DURATION" in event:
        end = start + parse_duration(first(event, "DURATION"))
    else:
        end = start + (timedelta(days=1) if all_day else timedelta(0))
    return start, max(end - start, timedelta(0)), all_day


def overlaps(start, duration, win_start, win_end):
    if duration:
        return start < win_end and start + duration > win_start
    return win_start <= start < win_end


def occurrences(ics_text, win_start, win_end, tz):
    """Все события, которые пересекаются с промежутком [win_start, win_end)."""
    events, _ = parse_calendar(ics_text)
    result = []
    moved = set()  # (UID, время) повторов, которые перенесли или отменили отдельно
    for ev in events:
        if "RECURRENCE-ID" in ev and "DTSTART" in ev:
            try:
                rid, _ = parse_dt(first(ev, "RECURRENCE-ID"), ev["RECURRENCE-ID"][0][0], tz)
                moved.add((first(ev, "UID"), rid))
            except ValueError:
                pass

    for ev in events:
        if "DTSTART" not in ev or first(ev, "STATUS").upper() == "CANCELLED":
            continue
        try:
            start, duration, all_day = event_info(ev, tz)
            starts = []
            rule = first(ev, "RRULE")
            if rule and "RECURRENCE-ID" not in ev:
                rr = rrulestr(fix_until(rule, start.tzinfo), dtstart=start)
                excluded = set()
                for params, value in ev.get("EXDATE", []):
                    for part in value.split(","):
                        if part.strip():
                            excluded.add(parse_dt(part, params, tz)[0])
                uid = first(ev, "UID")
                for occ in rr.between(win_start - duration - timedelta(days=1), win_end, inc=True):
                    if occ not in excluded and (uid, occ) not in moved:
                        starts.append(occ)
            else:
                starts.append(start)
            for occ in starts:
                if overlaps(occ, duration, win_start, win_end):
                    result.append({
                        "start": occ,
                        "end": occ + duration,
                        "all_day": all_day,
                        "summary": unescape(first(ev, "SUMMARY", "(без названия)")).strip(),
                        "location": unescape(first(ev, "LOCATION")).strip(),
                        "description": unescape(first(ev, "DESCRIPTION")).strip(),
                    })
        except (ValueError, KeyError, TypeError, OverflowError):
            continue  # одно кривое событие не должно ломать весь календарь
    result.sort(key=lambda e: (e["start"], not e["all_day"], e["summary"]))
    return result


# ---------- текст для Claude ----------

def _one_line(text, limit):
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def format_events(events, day_from, days, tz):
    if not events:
        return f"С {day_from:%d.%m.%Y} на {days} дн. событий нет."
    lines, current_day = [], None
    for e in events[:MAX_EVENTS]:
        start = e["start"].astimezone(tz)
        end = e["end"].astimezone(tz)
        day = max(start.date(), day_from)
        if day != current_day:
            current_day = day
            lines.append(f"\n{WEEKDAYS[day.weekday()]} {day:%d.%m.%Y}")
        if e["all_day"]:
            last = (end - timedelta(seconds=1)).date()
            when = "весь день" if last <= start.date() else f"весь день, до {last:%d.%m}"
        elif end.date() != start.date():
            when = f"{start:%d.%m %H:%M}–{end:%d.%m %H:%M}"
        elif end > start:
            when = f"{start:%H:%M}–{end:%H:%M}"
        else:
            when = f"{start:%H:%M}"
        line = f"  {when}  {_one_line(e['summary'], 120)}"
        if e["location"]:
            line += f" (место: {_one_line(e['location'], 80)})"
        if e["description"]:
            line += f" — {_one_line(e['description'], 150)}"
        lines.append(line)
    if len(events) > MAX_EVENTS:
        lines.append(f"\n…и ещё {len(events) - MAX_EVENTS} событий, сузьте период.")
    return "\n".join(lines).strip()


def read_events(raw_urls, date_from, days, tz_name):
    """Главная функция: события за days дней, начиная с date_from (YYYY-MM-DD).
    Возвращает готовый текст для Claude."""
    tz = get_zone(tz_name)
    urls = split_urls(raw_urls)
    if not urls:
        raise CalendarError("календарь не подключён: нет CALENDAR_ICS_URL")
    try:
        day_from = date.fromisoformat(str(date_from).strip()[:10])
    except ValueError:
        day_from = datetime.now(tz).date()
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 1
    days = min(max(days, 1), MAX_DAYS)
    win_start = datetime(day_from.year, day_from.month, day_from.day, tzinfo=tz)
    win_end = win_start + timedelta(days=days)

    events, errors = [], []
    for i, url in enumerate(urls, 1):
        try:
            events += occurrences(fetch(url), win_start, win_end, tz)
        except CalendarError as e:
            errors.append(f"календарь №{i}: {e}" if len(urls) > 1 else str(e))
    if errors and not events and len(errors) == len(urls):
        raise CalendarError("; ".join(errors))
    events.sort(key=lambda e: (e["start"], not e["all_day"], e["summary"]))
    text = format_events(events, day_from, days, tz)
    if errors:
        text += "\n\nНе удалось прочитать: " + "; ".join(errors)
    return f"Часовой пояс: {getattr(tz, 'key', 'UTC')}\n{text}"
