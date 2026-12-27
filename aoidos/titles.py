"""Tidy chapter titles: "BOOK I THE WRATH OF JUNO" becomes "Book I: The Wrath of Juno"."""

import re

ROMAN = r"(?=[IVXLC])C{0,3}(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
UNITS = "one|two|three|four|five|six|seven|eight|nine"
TEENS = (
    "ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen"
)
TENS = "twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
LABEL = re.compile(
    rf"(chapter|book|part|volume|canto|stave|section|act|scene|letter)\s+"
    rf"(\d+|{ROMAN}|{TEENS}|(?:{TENS})(?:[- ](?:{UNITS}))?|{UNITS})"
    r"(\s*(?:[.:)—–-]+(?=\s|$)|[—–]+(?!\d))|(?=\s|$))(?!\s*(?:hundred\b|of \d))\s*",
    re.I,
)
WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
SMALL = set(
    "a an and as at but by for from in into nor of on or over the to upon with".split()
)
ELISION = re.compile(r"\b([dlo]['’])([^\W\d_]{2})", re.I)  # D'Artagnan, O'Brien


def tidy_title(title: str) -> str:
    """Set off a title's number with a colon, and undo capitals. Other titles stay as they are."""
    title = " ".join(title.split())
    match = LABEL.match(title)
    if not match:
        return _undo_capitals(title)
    label, number, mark = match.groups()
    name = title[match.end():]
    if name and not mark and not title.isupper():
        # "Book I Loved" and "Part 2 and Part 3" are not a number and a name.
        if number == "I" or name[0].islower():
            return title
    number = number.upper() if re.fullmatch(ROMAN, number, re.I) else number.title()
    heading = f"{label.capitalize()} {number}"
    return f"{heading}: {_undo_capitals(name)}" if name else heading


def _undo_capitals(text: str) -> str:
    # "HARKER'S JOURNAL—continued" has capitals in only one of its parts.
    return "".join(map(_undo_part, re.split(r"([—(:;])", text)))


def _undo_part(text: str) -> str:
    words = list(WORD.finditer(text))
    # A short word on its own may be an acronym, and single letters are spaced out: "E M M A".
    if not text.isupper() or max(len(word[0]) for word in words) < (5 if len(words) == 1 else 2):
        return text
    starts = {words[0].start(), words[-1].start()}
    starts |= {word.start() for word in words if re.search(r"[.?!\"“]\s*$", text[:word.start()])}

    def change(match: re.Match) -> str:
        word = match[0]
        if re.fullmatch(ROMAN, word):  # Henry VIII, and the word I
            return word
        initial = len(word) == 1 and text[match.end():].startswith(".")
        if word.lower() in SMALL and match.start() not in starts and not initial:
            return word.lower()
        return ELISION.sub(lambda m: m[1].capitalize() + m[2].capitalize(), word.capitalize())

    return WORD.sub(change, text)
