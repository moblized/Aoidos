"""Write years the way they are said: 1206 as "twelve oh six"."""

import re

ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
# A year, and what may follow it: "1258–60" or "1240s".
YEAR = re.compile(
    r"(?<![\d,.$£€])(?<!\d[–-])\b(1\d{3}|20\d{2})(?:\s?[–-]\s?(\d{1,4})|(s))?\b(?![,.]\d|[–/-]\d|%)"
)
EITHER = re.compile(r"\b(1\d{3})/(\d{1,2})\b(?![,.]\d)")
EARLY_RANGE = re.compile(r"(?<![\d,.$£€–-])\b(\d{3})\s?–\s?(\d{1,4})\b(?![,.]\d|[–/-]\d|%)")
MARKS = {"r": "reigned", "d": "died", "b": "born", "c": "around"}
MARK = re.compile(r"\b([rdbc])\.\s?(?=c\.|\d{3})")


def say_years(text: str) -> str:
    """Spell out years, and abbreviations such as "r." and "c." before them."""
    text = MARK.sub(lambda match: f"{MARKS[match[1]]} ", text)
    text = EARLY_RANGE.sub(lambda match: f"{match[1]} to {_complete(match[1], match[2])}", text)
    text = EITHER.sub(
        lambda match: f"{_year(int(match[1]))} or {_short(int(_complete(*match.groups())))}", text
    )
    return YEAR.sub(_say, text)


def _say(match: re.Match) -> str:
    year, end, decade = match.groups()
    said = _year(int(year))
    if decade:
        return re.sub(r"y$", "ie", said) + "s"
    if not end:
        return said
    full = _complete(year, end)
    # "thirteen sixty-one to sixty-four", but "twelve ninety-nine to thirteen oh four".
    after = _short(int(full)) if full[:2] == year[:2] and len(end) < 4 else _year(int(full))
    return f"{said} to {after}"


def _complete(start: str, end: str) -> str:
    """Give a shortened year its first digits back: 1361 and 4 make 1364."""
    return start[: max(0, len(start) - len(end))] + end


def _year(year: int) -> str:
    if year % 1000 < 10:
        rest = year % 1000
        return f"{ONES[year // 1000]} thousand" + (f" {ONES[rest]}" if rest else "")
    if year % 100 == 0:
        return f"{_number(year // 100)} hundred"
    return f"{_number(year // 100)} {_short(year)}"


def _short(year: int) -> str:
    rest = year % 100
    return f"oh {ONES[rest]}" if rest < 10 else _number(rest)


def _number(number: int) -> str:
    if number < 20:
        return ONES[number]
    ten, one = divmod(number, 10)
    return TENS[ten - 2] + (f"-{ONES[one]}" if one else "")
