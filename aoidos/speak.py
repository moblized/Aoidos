"""Read chapters aloud with an AI voice.

    aoidos-speak BOOK_DIR [--chapter 1] [--engine gemini] [--voice storyteller-12]

BOOK_DIR is a folder written by ``aoidos-split``, or a single text file. Each
chapter becomes a WAV file with the same base name, ready for ``aoidos.join``.

Gemini reads by default. If it can't be used, such as when its credits run out,
a free engine takes over from the start of that chapter.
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

from .errors import Unavailable, VoiceError
from .voices import ENGINES

SENTENCE_PAUSE = 0.25  # seconds of silence after each kind of break
PARAGRAPH_PAUSE = 0.8  # long enough to notice when the book is played at 1.5x
SCENE_PAUSE = 2.0
CLOSERS = "\"'”’)]"
HEADING = re.compile(r"(chapter|part|book|volume|section|act|scene) ([ivxlc]+)\b(?!['’])", re.I)
YEARS = re.compile(r"(?<=\b\d{4}),(?=\d{4}\b)")
CAPITALS = re.compile(r"\b[A-Z]+(?:[ -][A-Z]+)+\b|\b[A-Z]{5,}\b")
ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


class SpeakError(Exception):
    """A problem with the input files that the caller can fix."""


@dataclass(frozen=True)
class Piece:
    """Text for one request to the voice engine, and the silence after it."""

    text: str
    pause: float


def split_text(text: str, limit: int = 400) -> list[Piece]:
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


def merge_paragraphs(pieces: list[Piece], limit: int) -> list[Piece]:
    """Join neighbouring paragraphs up to ``limit`` characters, but not across scenes.

    They are joined by a single line break: Gemini often skipped what came after
    a blank line.
    """
    merged: list[Piece] = []
    for piece in pieces:
        if merged and merged[-1].pause == PARAGRAPH_PAUSE:
            text = f"{merged[-1].text}\n{piece.text}"
            if len(text) <= limit:
                merged[-1] = Piece(text, piece.pause)
                continue
        merged.append(piece)
    return merged


def _readable(text: str) -> str:
    """Rewrite what the engines misread: numerals in headings, years and capitals.

    Phonon says "CHAPTER XII" as "Chapter D 12" and garbles "ORANGE MARMALADE".
    It reads "1367,1369" as one number.
    A short word in capitals on its own may be an acronym, so it stays.
    """
    if heading := HEADING.match(text):
        text = f"{heading[1].capitalize()} {_roman(heading[2])}{text[heading.end():]}"
    text = YEARS.sub(", ", text)
    return CAPITALS.sub(lambda match: match[0].lower(), text)


def _roman(numeral: str) -> int:
    values = [ROMAN[letter] for letter in numeral.lower()]
    return sum(-a if a < b else a for a, b in zip(values, [*values[1:], 0]))


def _room(text: str, limit: int) -> int:
    """Allow fewer characters where there are many digits, which take longer to say.

    Phonon stopped before the end of a sentence with ten dates in it.
    """
    digits = sum(map(str.isdigit, text[:limit]))
    return max(limit // 2, limit - 3 * digits)


def _cut(text: str, limit: int) -> list[str]:
    parts = []
    while len(text) > (room := _room(text, limit)):
        end = _last_break(text, room)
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
    pieces = split_text(text, engine.max_chars)
    if engine.reads_paragraphs:
        pieces = merge_paragraphs(pieces, engine.max_chars)
    if not pieces:
        raise SpeakError("there is nothing to read")
    # The final name appears only once the whole chapter is there.
    partial = output.with_name(output.name + ".part")
    try:
        with wave.open(str(partial), "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            # A voice server's rate is known only from its first reply, so it is set again there.
            file.setframerate(engine.sample_rate or 24000)
            for piece in pieces:
                samples = engine.speak(piece.text, voice)
                if not len(samples):
                    raise SpeakError(f"the voice engine returned no audio for: {piece.text}")
                if not file.getnframes():
                    file.setframerate(engine.sample_rate)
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
    parser.add_argument("--engine", choices=ENGINES, default="gemini",
                        help="voice engine (default: %(default)s)")
    parser.add_argument("--voice", help="voice name (default: the engine's own)")
    parser.add_argument("--fallback", choices=["phonon", "kokoro", "none"], default="phonon",
                        help="engine to use when Gemini can't be, such as when its credits "
                             "run out (default: %(default)s)")
    parser.add_argument("--fallback-voice", help="voice name for the fallback engine")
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
        # Each entry is an engine's name and voice. The later one takes over from
        # the earlier one for good, so that the narrator changes at most once.
        narrators = [(args.engine, args.voice)]
        if args.fallback not in ("none", args.engine):
            voice = args.fallback_voice
            if not voice and args.voice:
                # Stay with the same kind of voice if the fallback has one.
                counterparts = getattr(ENGINES[args.fallback], "CAST", {})
                voice = counterparts.get(args.voice.lower())
            narrators.append((args.fallback, voice))
        engine = None
        for chapter, output in jobs:
            text = chapter.read_text(encoding="utf-8")
            output.parent.mkdir(parents=True, exist_ok=True)
            while True:
                name, voice = narrators[0]
                started = time.monotonic()
                try:
                    engine = engine or ENGINES[name]()
                    voice = voice or engine.default_voice
                    seconds = speak_text(text, engine, voice, output)
                    break
                except Unavailable as error:
                    if len(narrators) == 1:
                        raise
                    narrators.pop(0)
                    engine = None
                    print(f"{error}. {narrators[0][0]} reads from {chapter.name} on.",
                          file=sys.stderr)
            took = time.monotonic() - started
            print(f"{output}: {seconds / 60:.1f} min of audio by {name}, {voice}, "
                  f"in {took:.0f} s", flush=True)
    except (SpeakError, VoiceError, OSError, UnicodeDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
