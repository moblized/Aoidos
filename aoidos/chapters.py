"""Divide a book into chapters, in reading order, ready for narration."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from pathlib import Path

from .epub import Epub, TocEntry, read_epub
from .markup import Block, clean, extract_blocks
from .titles import tidy_title

NUMBER = r"(\d+|[ivxlc]+)"
CHAPTER = re.compile(
    rf"chapter[ivxlc\d]*\b|(letter|stave|canto|scene|kapitel|chapitre|cap[ií]tulo|capitolo)\b"
    rf"|{NUMBER}\s*([.:)—–-]\s*(?!\d)|$)",
    re.I,
)
PART = re.compile(
    r"(part|book|volume|vol\.|section|act|teil|buch|partie|livre|tome|parte|libro)\b", re.I
)
BOILERPLATE = re.compile(
    r"(table of )?contents( page)?|cover( (page|image))?|(half[- ]?)?title([- ]page)?"
    r"|copyright( (page|notice|information))?|list of .*|(illustrations|figures|tables|maps|photographs)"
    r"|(pronouncing |general )?index|glossary.*|(foot|end)?notes"
    r"|((select(ed)?|general) )?bibliography|references|works cited|(list of )?abbreviations"
    r"|appendix\b.*|appendices"
    r"|(persons|characters|names)"
    r"(,? (and )?(people|places|personifications|gods))+( in .*)?"
    r"|landmarks|colophon|transcriber.?s notes?"
    r"|(the )?(full )?project gutenberg.*|also by.*|(other )?books by.*|newsletter.*",
    re.I,
)
GUTENBERG_START = re.compile(r"\*{3}\s*START OF (THE|THIS) PROJECT GUTENBERG", re.I)
GUTENBERG_END = re.compile(
    r"\*{3}\s*END OF (THE|THIS) PROJECT GUTENBERG|End of (the )?Project Gutenberg", re.I
)


LEGAL = re.compile(r"all rights reserved|\bISBN\b", re.I)
SYMBOL_NOTE = re.compile(r"[*†‡]+\s?[^\W\d_]")
SYMBOL_MARK = re.compile(r"(?<=\S)[*†‡]+(?!\w)|(?<!\S)[*†‡]+(?!\S)")
INTRODUCTION = re.compile(r"(preface|foreword|introduction|prologue)\b", re.I)
BRACKET_NOTE = re.compile(r"\s*\[Footnote[^\]]*\]", re.I)
FRONT_WORDS = 100  # a shorter passage on a title page is not worth a chapter
TITLE_PAGE_WORDS = 20  # a shorter section before the first chapter is a title page
LONG_WORDS = 30_000  # about three hours of audio, so probably several chapters


@dataclass
class Chapter:
    title: str
    text: str
    part: str = ""
    opening: str = ""  # the part's heading and epigraph, when a part starts here

    @property
    def narration(self) -> str:
        """Everything to read aloud, in order."""
        return "\n\n".join(filter(None, [self.opening, self.title, self.text]))

    @property
    def words(self) -> int:
        return len(self.narration.split())


@dataclass
class Skipped:
    title: str
    words: int
    reason: str


@dataclass
class Book:
    title: str
    author: str
    language: str
    chapters: list[Chapter]
    skipped: list[Skipped] = field(default_factory=list)


@dataclass
class _Section:
    title: str
    start: int
    container: bool = False  # it holds chapters, and is not one itself
    is_part: bool = False  # a container whose heading is read aloud
    part: str = ""
    listed: bool = True


def _norm(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _chapter_number(title: str) -> int | None:
    """The number of a "Chapter 7" or "Chapter VII" title."""
    match = re.match(r"chapter\s*(?:(\d+)|([ivxlc]+))\b", title, re.I)
    if not match:
        return None
    if match[1]:
        return int(match[1])
    values = [dict(i=1, v=5, x=10, l=50, c=100)[letter] for letter in match[2].lower()]
    pairs = zip(values, values[1:] + [0])
    return sum(-value if value < following else value for value, following in pairs)


def _straighten(toc: list[TocEntry]) -> list[TocEntry]:
    """Repair a table of contents that nests chapters inside other chapters.

    Some books mix up their heading sizes, so that Chapter 8 is listed inside
    Chapter 7 and the sections of Chapter 2 are listed beside it. The chapter
    numbers are more reliable than the nesting there.
    """
    numbers = [_chapter_number(entry.title) for entry in toc]
    outer: int | None = None
    jumbled = False
    for entry, number in zip(toc, numbers):
        if outer is not None and entry.depth <= outer:
            outer = None
        if number is not None:
            jumbled = jumbled or outer is not None
            outer = entry.depth if outer is None else outer
    if not jumbled:
        return toc

    repaired = []
    for index, (entry, number) in enumerate(zip(toc, numbers)):
        previous = next((n for n in reversed(numbers[:index]) if n is not None), None)
        following = next((n for n in numbers[index:] if n is not None), None)
        if number is not None:
            depth = 1
        elif previous is None or PART.match(entry.title) or _is_boilerplate(entry.title):
            depth = min(entry.depth, 1)
        elif following == previous + 1 or following is None and entry.depth > 0:
            depth = 2  # a section of the chapter before it
        else:
            depth = 1
        repaired.append(replace(entry, depth=depth))
    return repaired


def _toc_sections(toc: list[TocEntry], book_title: str, locate) -> list[_Section]:
    """The entries that are chapters, and the parts that hold them.

    Tables of contents nest in two ways: parts that hold chapters, which are
    opened up, and chapters that hold smaller sections, which stay whole.
    """
    sections: list[_Section] = []

    def visit(entries: list[TocEntry], part: str) -> None:
        index = 0
        outer = part
        while index < len(entries):
            entry = entries[index]
            end = index + 1
            while end < len(entries) and entries[end].depth > entry.depth:
                end += 1
            inside = entries[index + 1 : end]
            is_chapter = bool(CHAPTER.match(entry.title))
            opens = not is_chapter and bool(inside) and (
                bool(PART.match(entry.title))
                or any(CHAPTER.match(e.title) or PART.match(e.title) for e in inside)
            )
            # Some books list a part beside its chapters instead of around them.
            beside = (
                not inside
                and bool(PART.match(entry.title))
                and end < len(entries)
                and bool(CHAPTER.match(entries[end].title))
            )
            if beside:
                part = outer
            # A preface can be listed inside the title page.
            front = not any(s.is_part or CHAPTER.match(s.title) for s in sections)
            title_page = (
                front
                and not is_chapter
                and not opens
                and any(INTRODUCTION.match(e.title) for e in inside)
            )
            named = bool(entry.title) and not _is_boilerplate(entry.title)
            is_part = beside or opens and named and not _names_book(entry.title, book_title)
            opens = opens or title_page
            position = locate(entry)
            if position is not None:
                sections.append(_Section(entry.title, position, opens or beside, is_part, part))
            if beside:
                part = entry.title
            if opens:
                visit(inside, entry.title if is_part else part)
            index = end

    # A single outer entry is the book itself.
    top = [entry for entry in toc if entry.depth == toc[0].depth] if toc else []
    if len(top) == 1 and len(toc) > 2 and not CHAPTER.match(toc[0].title):
        position = locate(toc[0])
        if position is not None:
            sections.append(_Section(toc[0].title, position, True))
        toc = toc[1:]
    visit(_straighten(toc), "")
    return sorted(sections, key=lambda section: section.start)


def _heading_sections(blocks: list[Block], starts: list[int]) -> list[_Section]:
    """Without a table of contents, each page that opens with a heading starts a chapter."""
    sections = []
    for start, end in zip(starts, starts[1:] + [len(blocks)]):
        first = next((b for b in blocks[start:end] if b.text), None)
        if first and first.heading:
            sections.append(_Section(first.text, start))
    if len(sections) > 1:
        return sections
    headings = [i for i, b in enumerate(blocks) if b.heading]
    numbered = [i for i in headings if CHAPTER.match(blocks[i].text)]
    return [_Section(blocks[i].text, i) for i in numbered or headings]


def _split_long(sections: list[_Section], blocks: list[Block], end: int) -> list[_Section]:
    """Divide sections too long to be one chapter at the headings inside them."""
    result: list[_Section] = []
    stops = [section.start for section in sections[1:]] + [end]
    for section, stop in zip(sections, stops):
        result.append(section)
        if section.container or _is_boilerplate(section.title):
            continue
        body = range(section.start, min(stop, end))
        if sum(len(blocks[i].text.split()) for i in body) < LONG_WORDS:
            continue
        # A heading right after another one belongs to the same title.
        inner = [i for i in body[1:] if blocks[i].heading and not blocks[i - 1].heading]
        levels = [blocks[i].level for i in inner]
        level = next((n for n in range(1, 7) if levels.count(n) > 1), None)
        result.extend(
            _Section(blocks[i].text, i, part=section.part)
            for i in inner
            if blocks[i].level == level
        )
    return result


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def _use_title_list(blocks: list[Block]) -> list[Block]:
    """Remove a list of section titles that opens a chapter, and use it.

    The titles come later in the same order, each as a line of its own. That
    also finds titles that the book formats like any other line.
    """
    for index, block in enumerate(blocks[:6]):
        listed = _words(block.text)
        if block.level or block.section_title or block.stanza or len(listed) < 6:
            continue
        found: list[int] = []
        position = matched = 0
        for later in range(index + 1, len(blocks)):
            title = _words(blocks[later].text)
            if not title or len(title) > len(listed) - position:
                continue
            # Skip ahead only for a longer title, in case one is spelled differently.
            last = len(listed) - len(title) if len(title) > 1 else position
            for start in range(position, last + 1):
                if listed[start : start + len(title)] == title:
                    found.append(later)
                    position = start + len(title)
                    matched += len(title)
                    break
        if len(found) >= 3 and matched >= 0.6 * len(listed):
            titled = [
                replace(b, section_title=not b.level, stanza=0) if i in found else b
                for i, b in enumerate(blocks)
            ]
            return titled[:index] + titled[index + 1 :]
    return blocks


def _drop_bracket_notes(blocks: list[Block]) -> list[Block]:
    """Remove "[Footnote: ...]", which can run over several paragraphs."""
    kept: list[Block] = []
    index = 0
    while index < len(blocks):
        block = blocks[index]
        text = BRACKET_NOTE.sub("", block.text)
        start = re.search(r"\s*\[Footnote", text, re.I)
        if start:
            for end in range(index + 1, min(index + 8, len(blocks))):
                before, bracket, after = blocks[end].text.partition("]")
                if bracket and "[" not in before:
                    text = text[: start.start()] + after
                    index = end
                    break
        kept.append(replace(block, text=text.strip()))
        index += 1
    return kept


def _drop_link_lists(blocks: list[Block]) -> list[Block]:
    """Remove runs of links, which are contents pages inside the text."""
    kept: list[Block] = []
    run: list[Block] = []
    for block in [*blocks, Block("")]:
        if block.link:
            run.append(block)
            continue
        if len(run) < 3:
            kept.extend(run)
        run = []
        kept.append(block)
    return kept[:-1]


def _drop_symbol_notes(blocks: list[Block]) -> list[Block]:
    """Remove notes marked with * or †, which older books put between paragraphs."""
    kept: list[Block] = []
    for block in blocks:
        recent = "\n".join(b.text for b in kept[-3:])
        if SYMBOL_NOTE.match(block.text) and re.search(r"\S[*†‡]", recent):
            continue
        kept.append(block)
    return [replace(b, text=clean(SYMBOL_MARK.sub("", b.text))) for b in kept]


def _front_passages(blocks: list[Block]) -> list[list[Block]]:
    """Divide front matter at its headings, to find a preface that the contents omit."""
    passages: list[list[Block]] = [[]]
    for block in blocks:
        if block.heading and any(not b.heading for b in passages[-1]):
            passages.append([])
        passages[-1].append(block)
    return passages


def _is_narrated(passage: list[Block]) -> bool:
    if not passage or not passage[0].heading or _is_boilerplate(passage[0].text):
        return False
    text = _render(passage)
    return len(text.split()) >= FRONT_WORDS and not LEGAL.search(text)


def _is_boilerplate(title: str) -> bool:
    return bool(BOILERPLATE.fullmatch(title.strip(" .:")))


def _names_book(title: str, book_title: str) -> bool:
    """Whether a heading is the book's title, or its subtitle on a line of its own."""
    words, book_words = (
        f" {' '.join(re.findall(r'[^\W_]+', text.casefold()))} " for text in (title, book_title)
    )
    return bool(words.strip()) and words in book_words and not CHAPTER.match(title)


def _split_title(title: str, blocks: list[Block]) -> tuple[str, list[Block]]:
    """Take the chapter's own heading off the text, so it is not read twice."""
    leading = []
    for block in blocks:
        if not block.heading:
            break
        leading.append(block.text)
    for count in range(len(leading), 0, -1):
        heading = ". ".join(text.rstrip(".") for text in leading[:count])
        if _norm(heading) == _norm(title):
            return title, blocks[count:]
        # The page can say more than the contents: "Chapter 1" above "The Storm".
        if title and _norm(heading).endswith(_norm(title)):
            return heading, blocks[count:]
        # The contents can say too much, such as a picture's caption.
        if CHAPTER.match(heading) and _norm(title).endswith(_norm(heading)):
            return heading, blocks[count:]
    # The contents and the page can differ by a word or two.
    for count in range(1, len(leading) + 1):
        heading = _norm("".join(leading[:count]))
        if SequenceMatcher(None, heading, _norm(title)).ratio() > 0.9:
            return title, blocks[count:]
    for count in range(len(leading), 0, -1):
        heading = _norm("".join(leading[:count]))
        if heading and _norm(title).startswith(heading):
            return title, blocks[count:]
    return title, blocks


def _render(blocks: list[Block]) -> str:
    text = ""
    gap = ""
    previous = Block("")
    for block in blocks:
        if block.scene_break:
            gap = "\n\n\n"
        elif block.text:
            if block.section_title:
                gap = "\n\n\n"
            elif gap == "\n\n" and block.stanza and block.stanza == previous.stanza:
                # A block of several lines is a whole stanza by itself.
                if "\n" not in previous.text + block.text:
                    gap = "\n"
            text += (gap if text else "") + block.text
            gap = "\n\n"
            previous = block
    return text


def split_book(epub: Epub) -> Book:
    blocks: list[Block] = []
    starts: list[int] = []
    first_block: dict[str, int] = {}
    anchors: dict[tuple[str, str], int] = {}
    for path, page in epub.documents:
        first_block.setdefault(path.lower(), len(blocks))
        starts.append(len(blocks))
        for block in extract_blocks(page):
            for anchor in block.anchors:
                anchors.setdefault((path.lower(), anchor), len(blocks))
            blocks.append(block)

    begin, end = 0, len(blocks)
    for index, block in enumerate(blocks):
        if GUTENBERG_START.search(block.text):
            begin = index + 1
        elif GUTENBERG_END.search(block.text):
            end = index
            break

    def locate(entry: TocEntry) -> int | None:
        page = first_block.get(entry.path.lower())
        if page is None:
            return None
        return anchors.get((entry.path.lower(), entry.fragment), page)

    sections = _toc_sections(epub.toc, epub.title, locate) or _heading_sections(blocks, starts)
    if not sections:
        sections = [_Section(epub.title or "Untitled", 0)]
    sections = _split_long(sections, blocks, end)
    if sections[0].start > begin:
        sections.insert(0, _Section("", begin, listed=False))

    book = Book(epub.title, epub.author, epub.language, [])
    beside_part = ""  # a part whose heading shares a section with its first chapter
    opening: list[Block] = []  # a part's heading and epigraph, read with its first chapter
    for index, section in enumerate(sections):
        stop = sections[index + 1].start if index + 1 < len(sections) else len(blocks)
        body = _drop_link_lists(blocks[max(section.start, begin) : min(stop, end)])
        body = _use_title_list(_drop_symbol_notes(_drop_bracket_notes(body)))
        while len(body) > 1 and (not body[-1].text or _is_boilerplate(body[-1].text)):
            body.pop()  # a title such as "Notes" whose own text is already left out
        words = len(_render(body).split())
        if not words:
            continue
        names_book = not book.chapters and _names_book(section.title, epub.title)
        if section.listed and _is_boilerplate(section.title):
            book.skipped.append(Skipped(section.title, words, "not narrated"))
        elif section.is_part:
            opening.extend(body)
        elif section.container or not section.listed or names_book and len(sections) > 1:
            left_out = 0
            for passage in _front_passages(body):
                if _is_narrated(passage):
                    title, rest = _split_title(passage[0].text, passage)
                    book.chapters.append(Chapter(title, _render(rest)))
                else:
                    left_out += len(_render(passage).split())
            if left_out:
                title = section.title or "(before the first chapter)"
                book.skipped.append(Skipped(title, left_out, "title page or front matter"))
        elif (
            not book.chapters
            and words < TITLE_PAGE_WORDS
            and not CHAPTER.match(section.title)
            and len(_render(blocks[stop:end]).split()) >= FRONT_WORDS
        ):
            book.skipped.append(Skipped(section.title, words, "title page or front matter"))
        else:
            label = re.sub(r"\[\d+\]", "", section.title)  # note marks
            title, body = _split_title(label, body)
            numbered = _chapter_number(title) is not None
            if not numbered:
                beside_part = ""
                if body and body[0].heading and _chapter_number(body[0].text) is not None:
                    beside_part = title
                    opening.append(Block(title, 1))
                    title, body = body[0].text, body[1:]
            title = title or f"Chapter {len(book.chapters) + 1}"
            title = re.sub(r"(?i)\b(chapter)(?=[ivxlc\d]+\b)", r"\1 ", title)
            text = _render(body)
            if text:
                book.chapters.append(Chapter(title, text, section.part or beside_part, _render(opening)))
                opening = []
    for chapter in book.chapters:
        chapter.title = tidy_title(chapter.title)
    return book


def read_book(path: str | Path) -> Book:
    return split_book(read_epub(path))
