"""Read chapters aloud with an AI voice.

    aoidos-speak BOOK_DIR [--chapter 1] [--engine phonon] [--voice Bryony]

BOOK_DIR is a folder written by ``aoidos-split``, or a single text file. Each
chapter becomes a WAV file with the same base name, ready for ``aoidos.join``.
"""

from __future__ import annotations

import argparse
import array
import json
import os
import re
import sys
import time
import wave
from dataclasses import dataclass
from pathlib import Path

from .voices import ENGINES, VoiceError

MAX_CHARS = 400  # per request; both engines read this much without losing words
SENTENCE_PAUSE = 0.25  # seconds of silence after each kind of break
PARAGRAPH_PAUSE = 0.6
SCENE_PAUSE = 1.5
CLOSERS = "\"'”’)]"
HEADING = re.compile(r"(chapter|part|book|volume|section|act|scene) ([ivxlc]+)\b(?!['’])", re.I)
CAPITALS = re.compile(r"\b[A-Z]+(?:[ -][A-Z]+)+\b|\b[A-Z]{5,}\b")
ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


class SpeakError(Exception):
    """A problem with the input files that the caller can fix."""


@dataclass(frozen=True)
class Piece:
    """Text for one request to the voice engine, and the silence after it."""

    text: str
    pause: float


def split_text(text: str, limit: int = MAX_CHARS) -> list[Piece]:
    """Cut a chapter into pieces of at most ``limit`` characters.

    One blank line separates paragraphs and two or more mark a scene break. A
    long paragraph is cut between sentences, then clauses, then words.
    """
    text = text.replace("\r\n", "\n").strip()
    pieces: list[Piece] = []
    blocks = re.split(r"(\n(?:[ \t]*\n)+)", text)
    for paragraph, gap in zip(blocks[::2], [*blocks[1::2], ""]):
        pause = SCENE_PAUSE if gap.count("\n") > 2 else PARAGRAPH_PAUSE
        parts = _cut(_readable(" ".join(paragraph.split())), limit)
        parts = [part for part in parts if any(map(str.isalnum, part))]
        if parts:
            pieces += [Piece(part, SENTENCE_PAUSE) for part in parts[:-1]]
            pieces.append(Piece(parts[-1], pause))
        elif pieces:  # a line such as "* * *" is a scene break, not speech
            pieces[-1] = Piece(pieces[-1].text, SCENE_PAUSE)
    return pieces


def _readable(text: str) -> str:
    """Rewrite what the engines misread: numerals in headings, and capitals.

    Phonon says "CHAPTER XII" as "Chapter D 12" and garbles "ORANGE MARMALADE".
    A short word in capitals on its own may be an acronym, so it stays.
    """
    if heading := HEADING.match(text):
        text = f"{heading[1].capitalize()} {_roman(heading[2])}{text[heading.end():]}"
    return CAPITALS.sub(lambda match: match[0].lower(), text)


def _roman(numeral: str) -> int:
    values = [ROMAN[letter] for letter in numeral.lower()]
    return sum(-a if a < b else a for a, b in zip(values, [*values[1:], 0]))


def _cut(text: str, limit: int) -> list[str]:
    parts = []
    while len(text) > limit:
        end = _last_break(text, limit)
        parts.append(text[:end].strip())
        text = text[end:].strip()
    return [*parts, text]


def _last_break(text: str, limit: int) -> int:
    window = text[: limit + 1]
    for marks in (".!?…", ";:,—"):
        breaks = re.finditer(rf"[{marks}][{re.escape(CLOSERS)}]*(?=\s)|—", window)
        ends = [match.end() for match in breaks if match[0][0] in marks]
        # A cut very early in the window would leave a scrap of speech.
        if ends and limit // 4 <= ends[-1] <= limit:
            return ends[-1]
    space = window.rfind(" ")
    return space if space > 0 else limit


def speak_text(text: str, engine, voice: str, output: Path) -> float:
    """Write ``text`` as speech to ``output`` and return its length in seconds."""
    pieces = split_text(text)
    if not pieces:
        raise SpeakError("there is nothing to read")
    # The final name appears only once the whole chapter is there.
    partial = output.with_name(output.name + ".part")
    try:
        with wave.open(str(partial), "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(engine.sample_rate)
            for piece in pieces:
                samples = engine.speak(piece.text, voice)
                if not len(samples):
                    raise SpeakError(f"the voice engine returned no audio for: {piece.text}")
                file.writeframes(_pcm(samples))
                file.writeframes(bytes(2 * round(piece.pause * engine.sample_rate)))
            seconds = file.getnframes() / engine.sample_rate
        os.replace(partial, output)
    finally:
        partial.unlink(missing_ok=True)
    return seconds


def _pcm(samples) -> bytes:
    pcm = array.array("h", (round(max(-1.0, min(1.0, float(s))) * 32767) for s in samples))
    if sys.byteorder == "big":
        pcm.byteswap()
    return pcm.tobytes()


def find_chapters(source: Path, numbers: list[int] | None = None) -> list[Path]:
    """List the text files to read, in order. ``numbers`` count from 1."""
    if source.is_file():
        if numbers:
            raise SpeakError("--chapter needs a book folder, not a single file")
        return [source]
    manifest = source / "book.json"
    try:
        names = [entry["file"] for entry in json.loads(manifest.read_text("utf-8"))["chapters"]]
    except OSError as error:
        raise SpeakError(f"cannot read {manifest}: {error.strerror}") from error
    except (ValueError, KeyError, TypeError) as error:
        raise SpeakError(f"{manifest} does not have the expected layout") from error
    for number in numbers or []:
        if not 1 <= number <= len(names):
            raise SpeakError(f"there is no chapter {number}: the book has {len(names)}")
    chosen = names if not numbers else [names[n - 1] for n in sorted(set(numbers))]
    return [source / name for name in chosen]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aoidos-speak", description="Read chapters aloud with an AI voice."
    )
    parser.add_argument("source", type=Path, help="folder with book.json, or one text file")
    parser.add_argument("-o", "--output-dir", type=Path,
                        help="where the WAV files go (default: beside the text)")
    parser.add_argument("--chapter", type=int, action="append", metavar="N",
                        help="read only this chapter, counted from 1; can be repeated")
    parser.add_argument("--engine", choices=ENGINES, default="phonon",
                        help="voice engine (default: %(default)s)")
    parser.add_argument("--voice", help="voice name (default: the engine's own)")
    parser.add_argument("--overwrite", action="store_true",
                        help="replace existing audio instead of keeping it")
    args = parser.parse_args(argv)
    try:
        jobs = []
        for chapter in find_chapters(args.source, args.chapter):
            output = (args.output_dir or chapter.parent) / f"{chapter.stem}.wav"
            if output.exists() and not args.overwrite:
                print(f"{output} already exists, keeping it")
            else:
                jobs.append((chapter, output))
        if not jobs:
            return 0
        engine = ENGINES[args.engine]()
        voice = args.voice or engine.default_voice
        for chapter, output in jobs:
            output.parent.mkdir(parents=True, exist_ok=True)
            started = time.monotonic()
            seconds = speak_text(chapter.read_text(encoding="utf-8"), engine, voice, output)
            took = time.monotonic() - started
            print(f"{output}: {seconds / 60:.1f} min of audio in {took:.0f} s "
                  f"({seconds / took:.1f} times real time)", flush=True)
    except (SpeakError, VoiceError, OSError, UnicodeDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
