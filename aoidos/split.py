"""Command line: write an EPUB's chapters as text files ready for narration."""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

from .chapters import LONG_WORDS, Book, read_book
from .epub import EpubError


def _slug(title: str) -> str:
    title = re.sub(r"[–—]", "-", title).replace("æ", "ae").replace("œ", "oe")
    title = title.replace("Æ", "Ae").replace("Œ", "Oe")
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    plain = re.sub(r"['’]", "", plain.lower())
    return re.sub(r"[^a-z0-9]+", "-", plain)[:60].strip("-") or "chapter"


def write_book(book: Book, folder: Path) -> list[Path]:
    """Write one text file per chapter, plus book.json that lists them in order."""
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise FileExistsError(f"{folder} already exists and is not an empty folder")
    folder.mkdir(parents=True, exist_ok=True)
    chapters = []
    paths = []
    for number, chapter in enumerate(book.chapters, 1):
        path = folder / f"{number:03}-{_slug(chapter.title)}.txt"
        path.write_text(chapter.narration + "\n", encoding="utf-8", newline="\n")
        paths.append(path)
        chapters.append(
            {
                "title": chapter.title,
                "file": path.name,
                "part": chapter.part,
                "words": chapter.words,
            }
        )
    details = {
        "title": book.title,
        "author": book.author,
        "language": book.language,
        "chapters": chapters,
        "skipped": [vars(item) for item in book.skipped],
    }
    text = json.dumps(details, ensure_ascii=False, indent=2) + "\n"
    (folder / "book.json").write_text(text, encoding="utf-8", newline="\n")
    return paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aoidos-split",
        description="Split an EPUB into clean chapter text files, in reading order.",
    )
    parser.add_argument("epub", type=Path, help="the EPUB file to read")
    parser.add_argument("folder", type=Path, help="a new folder for the chapters")
    args = parser.parse_args(argv)

    try:
        book = read_book(args.epub)
        if not book.chapters:
            raise EpubError("No text to narrate was found in this EPUB.")
        paths = write_book(book, args.folder)
    except (EpubError, OSError) as error:
        print(f"aoidos-split: {error}", file=sys.stderr)
        return 1

    print(f"{book.title or 'Untitled'} by {book.author or 'an unknown author'}")
    for path, chapter in zip(paths, book.chapters):
        print(f"  {path.name}  ({chapter.words:,} words)")
    for item in book.skipped:
        print(f"  left out: {item.title}, {item.reason} ({item.words:,} words)")
    for chapter in book.chapters:
        if chapter.words >= LONG_WORDS:
            print(
                f"aoidos-split: warning: {chapter.title!r} is very long. "
                "The book may not mark where its chapters start.",
                file=sys.stderr,
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
