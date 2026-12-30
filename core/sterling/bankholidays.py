"""England's bank holidays, worked out rather than looked up: opening hours, buses and bins change on them."""
from __future__ import annotations

import datetime as dt

AHEAD = 7   # days


def _easter(y: int) -> dt.date:
    """Easter Sunday (the usual Gregorian sum)."""
    a, b, c = y % 19, y // 100, y % 100
    d = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - c % 4) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    return dt.date(y, f // 31, f % 31 + 1)


def year(y: int) -> dict[dt.date, str]:
    day = dt.timedelta(days=1)
    def monday(d: dt.date, last: bool = False) -> dt.date:   # the first on or after d, or the last on or before it
        return d - day * d.weekday() if last else d + day * (-d.weekday() % 7)
    easter = _easter(y)
    out = {easter - 2 * day: "Good Friday", easter + day: "Easter Monday", monday(dt.date(y, 5, 1)): "the early May bank holiday",
           monday(dt.date(y, 5, 31), True): "the spring bank holiday", monday(dt.date(y, 8, 31), True): "the summer bank holiday"}
    for m, d, name in ((1, 1, "New Year's Day"), (12, 25, "Christmas Day"), (12, 26, "Boxing Day")):
        real = on = dt.date(y, m, d)
        while on.weekday() > 4 or on in out:   # at a weekend, the next free weekday is given instead
            on += day
        out[on] = name if on == real else f"in place of {name}"
    return out


def line(today: dt.date) -> str:
    """For Claude: the bank holidays today and in the next week, or nothing."""
    every = {**year(today.year), **year(today.year + 1)}
    soon = [(d, n) for d, n in sorted(every.items()) if 0 <= (d - today).days <= AHEAD]
    if not soon:
        return ""
    said = "; ".join(f"{'today, ' if d == today else 'tomorrow, ' if (d - today).days == 1 else ''}{d:%A} {d.day} {d:%B} ({n})" for d, n in soon)
    return (f"Bank holidays: {said}. Places keep different hours on and around them: before you say one is open or closed, look up its hours for that date, "
            "and if you can't find them, say the usual ones may not apply.")
