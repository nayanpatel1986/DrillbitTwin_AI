"""Period phrases -> (start, stop, label). Deterministic; used by both the built-in router and the local model's tool calls."""
import re
from datetime import datetime, timedelta
from typing import Optional, Tuple

UNITS = {"s": 1, "sec": 1, "second": 1, "m": 60, "min": 60, "mins": 60, "minute": 60, "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600,
         "d": 86400, "day": 86400, "w": 604800, "wk": 604800, "week": 604800}
WORDNUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
           "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "half an": 0.5, "couple of": 2, "few": 3}
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
MAX_S = 31 * 86400

_REL = re.compile(r"\b(?:last|past|previous|over the last|in the last|for the last|within the last)?\s*"
                  r"(\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|half an|couple of|few)\s*"
                  r"(seconds?|secs?|minutes?|mins?|hours?|hrs?|h|days?|d|weeks?|wks?|w)\b")


def _unit(u: str) -> int:
    u = u.lower().rstrip("s") if u.lower() not in ("s",) else "s"
    return UNITS.get(u, UNITS.get(u[:3], 3600))


def _clock(txt: str, base: datetime) -> Optional[datetime]:
    m = re.match(r"\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$", txt.strip().lower())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3) == "pm" and h < 12:
        h += 12
    if m.group(3) == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    return base.replace(hour=h, minute=mi, second=0, microsecond=0)


def _date(txt: str, now: datetime) -> Optional[datetime]:
    t = txt.strip().lower()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:[ t](\d{1,2}):(\d{2}))?", t)
    if m:
        return now.replace(year=int(m.group(1)), month=int(m.group(2)), day=int(m.group(3)), hour=int(m.group(4) or 0), minute=int(m.group(5) or 0),
                           second=0, microsecond=0)
    m = re.match(r"(\d{1,2})\s*(?:st|nd|rd|th)?\s+([a-z]{3})[a-z]*(?:\s+(\d{4}))?", t) or None
    if m and m.group(2) in MONTHS:
        return now.replace(year=int(m.group(3) or now.year), month=MONTHS[m.group(2)], day=int(m.group(1)), hour=0, minute=0, second=0, microsecond=0)
    m = re.match(r"([a-z]{3})[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", t)
    if m and m.group(1) in MONTHS:
        return now.replace(year=int(m.group(3) or now.year), month=MONTHS[m.group(1)], day=int(m.group(2)), hour=0, minute=0, second=0, microsecond=0)
    return None


def parse_period(text: str, now: float, tz=None, default_s: Optional[float] = 3600.0) -> Optional[Tuple[float, float, str]]:
    """Returns (start, stop, label) or None when no period phrase is found and default_s is None."""
    q = (text or "").lower()
    nowdt = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now)
    mid = nowdt.replace(hour=0, minute=0, second=0, microsecond=0)

    def clip(a: float, b: float, lab: str):
        b = min(b, now)
        if b - a > MAX_S:
            a = b - MAX_S
            lab += " (limited to 31 days)"
        return (a, b, lab) if b > a else None

    m = re.search(r"\b(?:between|from)\s+(.+?)\s+(?:and|to|until|-)\s+(.+?)(?:[?.,]|$)", q)
    if m:
        a_txt, b_txt = m.group(1), m.group(2)
        da, db = _date(a_txt, nowdt), _date(b_txt, nowdt)
        if da and db:
            return clip(da.timestamp(), db.timestamp() + (86400 if db.hour == 0 and db.minute == 0 and ":" not in b_txt else 0), f"{a_txt} – {b_txt}")
        base = mid - timedelta(days=1) if "yesterday" in q else mid
        ca, cb = _clock(re.sub(r"(yesterday|today)", "", a_txt), base), _clock(re.sub(r"(yesterday|today)", "", b_txt), base)
        if ca and cb:
            if cb <= ca:
                cb += timedelta(days=1)
            if ca.timestamp() > now and "today" not in q:          # a clock range later than now means the most recent one
                ca, cb = ca - timedelta(days=1), cb - timedelta(days=1)
            return clip(ca.timestamp(), cb.timestamp(), f"{a_txt} – {b_txt}")
    m = re.search(r"\bsince\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b", q)
    if m:
        c = _clock(m.group(1), mid)
        if c:
            if c.timestamp() > now:
                c -= timedelta(days=1)
            return clip(c.timestamp(), now, f"since {m.group(1)}")
    if re.search(r"\b(the )?day before yesterday\b", q):
        return clip((mid - timedelta(days=2)).timestamp(), (mid - timedelta(days=1)).timestamp(), "day before yesterday")
    if re.search(r"\byesterday\b|\blast day\b", q):
        return clip((mid - timedelta(days=1)).timestamp(), mid.timestamp(), "yesterday")
    if re.search(r"\blast night\b", q):
        return clip((mid - timedelta(hours=6)).timestamp(), (mid + timedelta(hours=6)).timestamp(), "last night (18:00–06:00)")
    if re.search(r"\b(this|current) week\b", q):
        return clip((mid - timedelta(days=mid.weekday())).timestamp(), now, "this week")
    if re.search(r"\b(today|so far|this morning|since midnight)\b", q):
        return clip(mid.timestamp(), now, "today")
    m = re.search(r"\bon\s+(\d{4}-\d{2}-\d{2}|\d{1,2}\s*(?:st|nd|rd|th)?\s+[a-z]{3,9}(?:\s+\d{4})?|[a-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?)", q)
    if m:
        d = _date(m.group(1), nowdt)
        if d:
            return clip(d.timestamp(), (d + timedelta(days=1)).timestamp(), d.strftime("%d %b %Y"))
    m = _REL.search(q)
    if m and (m.group(1) not in ("a", "an") or re.search(r"(last|past|previous)\s+(a |an )?" + re.escape(m.group(2)), q)):
        n = float(WORDNUM.get(m.group(1), m.group(1))) if not m.group(1).replace(".", "").isdigit() else float(m.group(1))
        s = n * _unit(m.group(2))
        if s >= 60:
            return clip(now - s, now, f"last {m.group(1)} {m.group(2)}")
    m = re.search(r"\b(last|past|previous|this)\s+(hour|day|week|shift)\b", q)
    if m:
        s = {"hour": 3600, "day": 86400, "week": 604800, "shift": 43200}[m.group(2)]
        return clip(now - s, now, f"last {m.group(2)}" + (" (12 h)" if m.group(2) == "shift" else ""))
    if default_s is None:
        return None
    return clip(now - default_s, now, f"last {int(default_s // 3600)} h" if default_s >= 3600 else f"last {int(default_s // 60)} min")
