"""Turn an EPUB page into plain blocks of text that make sense read aloud."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from html.parser import HTMLParser

VOID = set("area base br col embed hr img input link meta param source track wbr".split())
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = HEADINGS | set(
    "address article aside blockquote body center dd div dl dt figure "
    "footer header hr li main ol p pre section table tr ul caption".split()
)
SKIPPED_TAGS = set(
    "head script style nav svg math audio video iframe object template rt rp figcaption".split()
)
# Values of epub:type and role (without "doc-") that are not part of the narration.
SKIPPED_KINDS = set(
    "pagebreak noteref footnote footnotes endnote endnotes rearnote rearnotes "
    "backlink toc landmarks page-list loi lot index cover titlepage halftitlepage "
    "copyright-page".split()
)
SKIPPED_CLASS = re.compile(
    r"(page-?_?(num(ber)?|no|break)s?|pb|foot-?notes?|end-?notes?|note-?ref|"
    r"footnote-?ref|fnanchor|(fig|img|image)?-?caption|pg-?header|pg-?footer|pg-boilerplate)", re.I
)
PAGE_ID = re.compile(r"(page|pg|p)[-_]?[\divxlc]+", re.I)
PAGE_TEXT = re.compile(r"[\[({]?\s*(page|pg?\.?)?\s*[\divxlc]+\s*[\])}]?", re.I)
NOTE_TEXT = re.compile(r"[\[(]\s*(\d{1,3}|[a-z])\s*[\])]|\d{1,3}|[*†‡§]+", re.I)
ORNAMENT = re.compile(r"[\s*•·⁂❦❧~#✻✽–—_-]+")


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Node | str] = field(default_factory=list)

    def walk(self) -> Iterator[Node]:
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()

    def text(self) -> str:
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)

    def kinds(self) -> set[str]:
        names = f"{self.attrs.get('epub:type', '')} {self.attrs.get('role', '')}"
        return {name.lower().removeprefix("doc-") for name in names.split()}


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack = [self.root]

    def _add(self, tag: str, attrs: list[tuple[str, str | None]]) -> Node:
        if tag in BLOCKS and self.stack[-1].tag == "p":
            self.stack.pop()  # an unclosed <p>
        node = Node(tag, {key: value or "" for key, value in attrs})
        self.stack[-1].children.append(node)
        return node

    def handle_starttag(self, tag, attrs):
        node = self._add(tag, attrs)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self._add(tag, attrs)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def parse_html(source: str) -> Node:
    builder = _TreeBuilder()
    builder.feed(source)
    builder.close()
    return builder.root


@dataclass
class Block:
    """One paragraph, heading or scene break, with the link targets it holds."""

    text: str
    level: int = 0  # 1 to 6 for a heading
    scene_break: bool = False
    link: bool = False  # the whole block is a link inside the book
    anchors: set[str] = field(default_factory=set)

    @property
    def heading(self) -> bool:
        return self.level > 0


def clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = re.sub("[\u00ad\u200b\u2060\ufeff]", "", text)  # invisible characters
    lines = (" ".join(line.split()) for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def _is_hidden(node: Node) -> bool:
    style = node.attrs.get("style", "").replace(" ", "").lower()
    return "hidden" in node.attrs or "display:none" in style


def _is_skipped(node: Node, in_heading: bool, in_sup: bool) -> bool:
    if node.tag in SKIPPED_TAGS or _is_hidden(node) or node.kinds() & SKIPPED_KINDS:
        return True
    names = node.attrs.get("class", "").split() + [node.attrs.get("id", "")]
    if any(SKIPPED_CLASS.fullmatch(name) for name in names):
        return True
    if node.tag not in ("a", "span", "sup"):
        return False
    text = node.text().strip()
    if PAGE_ID.fullmatch(node.attrs.get("id", "")) and PAGE_TEXT.fullmatch(text):
        return True
    # A linked number is a note mark, except in a heading, where it is
    # usually the chapter number linking back to the table of contents.
    links = [n for n in node.walk() if n.tag == "a" and "#" in n.attrs.get("href", "")]
    if not links or not NOTE_TEXT.fullmatch(text):
        return False
    return not in_heading or in_sup or node.tag == "sup"


class _Extractor:
    def __init__(self) -> None:
        self.blocks: list[Block] = []
        self.parts: list[str] = []
        self.linked = 0
        self.anchors: set[str] = set()

    def flush(self, level: int = 0) -> None:
        raw = "".join(self.parts)
        text = clean(raw)
        length = len("".join(raw.split()))
        link = length > 0 and self.linked == length
        self.parts, self.linked = [], 0
        if not text:
            return  # keep the anchors for the next block that has text
        if ORNAMENT.fullmatch(text):
            self.scene_break()
            return
        if level:
            text = text.replace("\n", " ")
        self.blocks.append(Block(text, level, link=link, anchors=self.anchors))
        self.anchors = set()

    def scene_break(self) -> None:
        self.blocks.append(Block("", scene_break=True, anchors=self.anchors))
        self.anchors = set()

    def visit(self, node: Node, level=0, link=False, sup=False, pre=False) -> None:
        if node.tag in BLOCKS and not (level and node.tag not in HEADINGS):
            self.flush(level)
        for name in ("id", "name"):
            if node.attrs.get(name):
                self.anchors.add(node.attrs[name])
        if _is_skipped(node, level > 0, sup):
            # Links may still point inside what is left out.
            for inner in node.walk():
                self.anchors.update(filter(None, [inner.attrs.get("id")]))
            return
        if node.tag == "br":
            self.parts.append("\n")
        elif node.tag == "hr":
            self.scene_break()
        elif node.tag == "img":
            # Decorated first letters are pictures whose description is the letter.
            alt = node.attrs.get("alt", "").strip()
            if len(alt) == 1 and alt.isalpha():
                self.parts.append(alt)

        if not level and node.tag in HEADINGS:
            level = int(node.tag[1])
        pre = pre or node.tag == "pre"
        href = node.attrs.get("href", "")
        link = link or (node.tag == "a" and bool(href) and "://" not in href)
        for child in node.children:
            if isinstance(child, Node):
                self.visit(child, level, link, sup or node.tag == "sup", pre)
                continue
            self.parts.append(child if pre else re.sub(r"\s+", " ", child))
            if link:
                self.linked += len("".join(child.split()))
        if node.tag in ("td", "th"):
            self.parts.append(" ")
        if node.tag in BLOCKS and (node.tag in HEADINGS or not level):
            self.flush(level)


def extract_blocks(page: Node) -> list[Block]:
    extractor = _Extractor()
    extractor.visit(page)
    extractor.flush()
    if extractor.anchors:
        extractor.blocks.append(Block("", anchors=extractor.anchors))
    return extractor.blocks
