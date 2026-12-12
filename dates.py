"""Reading dates and times the way people type them. Everything is UK time."""
import re
from datetime import date as Date, datetime, timedelta
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")


def now() -> datetime:
    return datetime.now(UK)


def today() -> Date:
    return now().date()


def parse_date(text: str) -> Date | None:
    """today, tomorrow, 24/12, 24/12/2026 or 2026-12-24"""
    t = (text or "").strip().lower()
    if t in ("today", "tonight"):
        return today()
    if t == "tomorrow":
        return today() + timedelta(days=1)
    try:
        return Date.fromisoformat(t)
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2,4}))?", t)
    if not m:
        return None
    day, month = int(m[1]), int(m[2])
    year = int(m[3]) if m[3] else today().year
    if year < 100:
        year += 2000
    try:
        d = Date(year, month, day)
    except ValueError:
        return None
    if not m[3] and d < today():  # "03/01" typed in December means next year
        d = d.replace(year=d.year + 1)
    return d


def parse_time(text: str) -> tuple[int, int] | None:
    """19:30, 1930, 7:30pm or 7pm. Returns (hour, minute)."""
    t = (text or "").strip().lower().replace(" ", "")
    m = re.fullmatch(r"(\d{1,2})(?:[:.]?(\d{2}))?(am|pm)?", t)
    if not m:
        return None
    hour, minute, ampm = int(m[1]), int(m[2] or 0), m[3]
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    if not ampm and m[2] is None and hour < 11:  # "7" on its own means 7pm
        hour += 12
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def ddmmyyyy(d: Date) -> str:
    return d.strftime("%d/%m/%Y")


def parse_duration(text: str) -> timedelta | None:
    """Accepts things like 10m, 2h, 1d, 1w, or combos like 1d12h."""
    matches = re.findall(r"(\d+)\s*([smhdw])", text.lower())
    if not matches or "".join(f"{n}{u}" for n, u in matches) != re.sub(r"\s+", "", text.lower()):
        return None
    units = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
    delta = timedelta()
    for amount, unit in matches:
        delta += timedelta(**{units[unit]: int(amount)})
    return delta if delta.total_seconds() > 0 else None


def format_duration(delta: timedelta) -> str:
    seconds = int(delta.total_seconds())
    parts = []
    for name, size in (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1)):
        if seconds >= size:
            count, seconds = divmod(seconds, size)
            parts.append(f"{count} {name}{'s' if count != 1 else ''}")
    return ", ".join(parts) or "0 seconds"
