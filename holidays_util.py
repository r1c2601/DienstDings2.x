from datetime import date, timedelta
from typing import Dict, Set


def _easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _repentance_day(year: int) -> date:
    nov23 = date(year, 11, 23)
    offset = (nov23.weekday() - 2) % 7
    if offset == 0:
        offset = 7
    return nov23 - timedelta(days=offset)


def get_german_holidays(year: int, state: str = "Sachsen") -> Dict[date, str]:
    st = (state or "Bundeseinheitlich (Bund)").strip()
    easter = _easter_sunday(year)

    holidays: Dict[date, str] = {
        date(year, 1, 1): "Neujahr",
        easter - timedelta(days=2): "Karfreitag",
        easter + timedelta(days=1): "Ostermontag",
        date(year, 5, 1): "Tag der Arbeit",
        easter + timedelta(days=39): "Christi Himmelfahrt",
        easter + timedelta(days=50): "Pfingstmontag",
        date(year, 10, 3): "Tag der Deutschen Einheit",
        date(year, 12, 25): "1. Weihnachtsfeiertag",
        date(year, 12, 26): "2. Weihnachtsfeiertag",
    }

    if st in ("Bayern", "Baden-Württemberg", "Sachsen-Anhalt"):
        holidays[date(year, 1, 6)] = "Heilige Drei Könige"

    if st in ("Berlin", "Mecklenburg-Vorpommern"):
        holidays[date(year, 3, 8)] = "Internationaler Frauentag"

    if st in ("Baden-Württemberg", "Bayern", "Hessen", "Nordrhein-Westfalen", "Rheinland-Pfalz", "Saarland"):
        holidays[easter + timedelta(days=60)] = "Fronleichnam"

    if st == "Bayern":
        holidays[date(year, 8, 15)] = "Mariä Himmelfahrt"

    if st in ("Thüringen", "Sachsen-Anhalt"):
        holidays[date(year, 9, 20)] = "Weltkindertag"

    if st in (
        "Brandenburg",
        "Bremen",
        "Hamburg",
        "Mecklenburg-Vorpommern",
        "Niedersachsen",
        "Sachsen",
        "Sachsen-Anhalt",
        "Schleswig-Holstein",
        "Thüringen",
    ):
        holidays[date(year, 10, 31)] = "Reformationstag"

    if st in ("Baden-Württemberg", "Bayern", "Nordrhein-Westfalen", "Rheinland-Pfalz", "Saarland"):
        holidays[date(year, 11, 1)] = "Allerheiligen"

    if st == "Sachsen":
        holidays[_repentance_day(year)] = "Buß- und Bettag"

    return holidays


def get_holiday_dates_for_month(year: int, month: int, state: str = "Sachsen") -> Set[int]:
    hols = get_german_holidays(year, state)
    return {d.day for d in hols if d.year == year and d.month == month}
