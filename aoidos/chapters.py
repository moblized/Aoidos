"""Divide a book into chapters, in reading order, ready for narration."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .epub import Epub, TocEntry, read_epub
from .markup import Block, clean, extract_blocks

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
    r"|copyright( (page|notice|information))?|(list of )?(illustrations|figures|tables|maps)"
    r"|index|(foot|end)?notes|landmarks|colophon|transcriber.?s notes?"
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
FRONT_WORDS = 100  # a shorter passage on a title page is not worth a chapter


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
    container: bool = False  # a part of the book that holds chapters
    part: str = ""
    listed: bool = True


def _norm(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _toc_sections(toc: list[TocEntry], locate) -> list[_Section]:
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
            position = locate(entry)
            if position is not None:
                sections.append(_Section(entry.title, position, opens or beside, part))
            if beside:
                part = entry.title
            if opens:
                visit(inside, entry.title if PART.match(entry.title) else part)
            index = end

    # A single outer entry is the book itself.
    top = [entry for entry in toc if entry.depth == toc[0].depth] if toc else []
    if len(top) == 1 and len(toc) > 2 and not CHAPTER.match(toc[0].title):
        position = locate(toc[0])
        if position is not None:
            sections.append(_Section(toc[0].title, position, True))
        toc = toc[1:]
    visit(toc, "")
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
        if _norm(heading) and _norm(title).startswith(_norm(heading)):
            return title, blocks[count:]
    return title, blocks


def _render(blocks: list[Block]) -> str:
    text = ""
    gap = ""
    for block in blocks:
        if block.scene_break:
            gap = "\n\n\n"
        elif block.text:
            text += (gap if text else "") + block.text
            gap = "\n\n"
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

    sections = _toc_sections(epub.toc, locate) or _heading_sections(blocks, starts)
    if not sections:
        sections = [_Section(epub.title or "Untitled", 0)]
    if sections[0].start > begin:
        sections.insert(0, _Section("", begin, listed=False))

    book = Book(epub.title, epub.author, epub.language, [])
    opening: list[Block] = []  # a part's heading and epigraph, read with its first chapter
    for index, section in enumerate(sections):
        stop = sections[index + 1].start if index + 1 < len(sections) else len(blocks)
        body = _drop_link_lists(blocks[max(section.start, begin) : min(stop, end)])
        body = _drop_symbol_notes(body)
        words = len(_render(body).split())
        if not words:
            continue
        is_part = section.container and bool(PART.match(section.title))
        names_book = not book.chapters and _names_book(section.title, epub.title)
        if section.listed and _is_boilerplate(section.title):
            book.skipped.append(Skipped(section.title, words, "not narrated"))
        elif is_part:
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
        else:
            title, body = _split_title(section.title, body)
            title = title or f"Chapter {len(book.chapters) + 1}"
            title = re.sub(r"(?i)\b(chapter)(?=[ivxlc\d]+\b)", r"\1 ", title)
            text = _render(body)
            if text:
                book.chapters.append(Chapter(title, text, section.part, _render(opening)))
                opening = []
    return book


def read_book(path: str | Path) -> Book:
    return split_book(read_epub(path))
