"""Join ordered chapter audio files into one M4B audiobook.

    python -m aoidos.join BOOK_DIR -o book.m4b [--cover cover.jpg]

BOOK_DIR holds ``book.json`` and one audio file per chapter::

    {"title": "...", "author": "...",
     "chapters": [{"title": "...", "file": "001-intro.txt"}, ...]}

Each chapter's audio shares the base name of its ``file``, so the entry above
is read from ``001-intro.wav``. Needs ``ffmpeg`` and ``ffprobe`` on the PATH.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

AUDIO_SUFFIXES = (".wav", ".flac", ".mp3", ".m4a", ".ogg", ".opus")
AAC_SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)
DEFAULT_PAUSE = 1.5  # seconds of silence between chapters
MAX_PAUSE = 60
BYTES_PER_SAMPLE = 2  # audio passes between the ffmpeg processes as s16le


class JoinError(Exception):
    """A problem with the input files that the caller can fix."""


@dataclass(frozen=True)
class Chapter:
    title: str
    audio: Path


@dataclass(frozen=True)
class Book:
    title: str
    author: str
    chapters: list[Chapter]


@dataclass(frozen=True)
class Marker:
    """Where a chapter sits in the audiobook, in samples."""

    title: str
    start: int
    end: int


def load_book(book_dir: Path, audio_dir: Path | None = None) -> Book:
    """Read ``book.json`` and find the audio file for every chapter."""
    manifest = book_dir / "book.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        title, author = data["title"], data["author"]
        entries = [(entry["title"], entry["file"]) for entry in data["chapters"]]
    except OSError as error:
        raise JoinError(f"cannot read {manifest}: {error.strerror}") from error
    except ValueError as error:
        raise JoinError(f"{manifest} is not valid JSON: {error}") from error
    except KeyError as error:
        raise JoinError(f"{manifest} has no {error} value") from error
    except TypeError as error:
        raise JoinError(f"{manifest} does not have the expected layout") from error

    folder = audio_dir or book_dir
    chapters = [Chapter(name, _find_audio(folder, file)) for name, file in entries]
    return Book(title, author, chapters)


def _find_audio(folder: Path, file: str) -> Path:
    stem = Path(file).stem
    for suffix in AUDIO_SUFFIXES:
        candidate = folder / (stem + suffix)
        if candidate.is_file():
            return candidate
    raise JoinError(f"no audio for chapter file {file!r}: expected {folder / stem}.wav")


def join_book(
    book: Book,
    output: Path,
    *,
    cover: Path | None = None,
    bitrate: str | None = None,
    pause: float = DEFAULT_PAUSE,
    overwrite: bool = False,
) -> list[Marker]:
    """Write ``book`` to ``output`` as an M4B and return the chapter markers.

    ``pause`` is the silence in seconds between chapters. It belongs to the end
    of the earlier chapter, so skipping to a chapter starts right on its audio.
    """
    if not book.chapters:
        raise JoinError("the book has no chapters")
    if not 0 <= pause <= MAX_PAUSE:
        raise JoinError(f"the pause must be between 0 and {MAX_PAUSE} seconds")
    if output.suffix.lower() != ".m4b":
        raise JoinError(f"the output name must end in .m4b: {output}")
    if output.exists() and not overwrite:
        raise JoinError(f"{output} already exists")
    if cover is not None:
        _check_cover(cover)

    rate, channels = _output_format(book.chapters)
    bitrate = bitrate or f"{64 * channels}k"

    output.parent.mkdir(parents=True, exist_ok=True)
    # Work beside the output, so that a failed run never leaves a partial book
    # under the final name.
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".aoidos-") as tmp:
        audio = Path(tmp, "audio.m4a")
        metadata = Path(tmp, "metadata.txt")
        finished = Path(tmp, "book.m4b")
        markers = _encode(book.chapters, audio, rate, channels, bitrate, pause)
        metadata.write_text(_ffmetadata(book, markers, rate), encoding="utf-8")
        _mux(audio, metadata, cover, finished)
        os.replace(finished, output)
    return markers


def _check_cover(cover: Path) -> None:
    try:
        with cover.open("rb") as file:
            head = file.read(8)
    except OSError as error:
        raise JoinError(f"cannot read cover {cover}: {error.strerror}") from error
    if not head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
        raise JoinError(f"the cover must be a JPEG or PNG image: {cover}")


def _output_format(chapters: list[Chapter]) -> tuple[int, int]:
    """Pick one sample rate and channel count that loses nothing from any chapter."""
    formats = [_probe(chapter.audio) for chapter in chapters]
    highest = max(rate for rate, _ in formats)
    rate = next((r for r in AAC_SAMPLE_RATES if r >= highest), AAC_SAMPLE_RATES[-1])
    return rate, min(2, max(channels for _, channels in formats))


def _probe(audio: Path) -> tuple[int, int]:
    result = _run(
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=sample_rate,channels", "-of", "json", _url(audio),
    )
    streams = json.loads(result).get("streams")
    if not streams:
        raise JoinError(f"{audio} has no audio")
    return int(streams[0]["sample_rate"]), int(streams[0]["channels"])


def _encode(
    chapters: list[Chapter],
    target: Path,
    rate: int,
    channels: int,
    bitrate: str,
    pause: float,
) -> list[Marker]:
    """Decode the chapters one after another into a single AAC encoder.

    Counting the samples on their way through puts each marker exactly on the
    chapter boundary. Encoding chapters separately would add padding to each
    one, and the markers would drift further from the audio with every chapter.
    """
    pcm = ["-f", "s16le", "-ar", str(rate), "-ac", str(channels)]
    frame_size = BYTES_PER_SAMPLE * channels
    silence = round(pause * rate)
    markers = []
    position = 0
    with tempfile.TemporaryFile() as log:
        encoder = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-v", "error", *pcm, "-i", "pipe:0",
             "-c:a", "aac", "-b:a", bitrate, _url(target)],
            stdin=subprocess.PIPE, stderr=log,
        )
        try:
            for chapter in chapters:
                size = _decode(chapter.audio, pcm, encoder.stdin)
                end = position + size // frame_size
                if end == position:
                    raise JoinError(f"{chapter.audio} has no audio")
                if len(markers) < len(chapters) - 1:
                    encoder.stdin.write(bytes(silence * frame_size))
                    end += silence
                markers.append(Marker(chapter.title, position, end))
                position = end
            encoder.stdin.close()
        except BrokenPipeError:
            pass  # the encoder stopped early; its exit status is reported below
        except BaseException:
            encoder.kill()
            raise
        finally:
            encoder.wait()
        if encoder.returncode:
            log.seek(0)
            raise JoinError(f"ffmpeg could not encode the book: {_text(log.read())}")
    return markers


def _decode(audio: Path, pcm: list[str], sink) -> int:
    """Copy the decoded audio into ``sink`` and return its size in bytes."""
    size = 0
    with tempfile.TemporaryFile() as log:
        decoder = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", _url(audio),
             "-map", "0:a:0", *pcm, "pipe:1"],
            stdout=subprocess.PIPE, stderr=log,
        )
        try:
            while block := decoder.stdout.read(1 << 20):
                sink.write(block)
                size += len(block)
        except BaseException:
            decoder.kill()
            raise
        finally:
            decoder.stdout.close()
            decoder.wait()
        if decoder.returncode:
            log.seek(0)
            raise JoinError(f"ffmpeg could not read {audio}: {_text(log.read())}")
    return size


def _ffmetadata(book: Book, markers: list[Marker], rate: int) -> str:
    lines = [
        ";FFMETADATA1",
        f"title={_escape(book.title)}",
        f"artist={_escape(book.author)}",
        f"album_artist={_escape(book.author)}",
        f"album={_escape(book.title)}",
        "genre=Audiobook",
        "media_type=2",  # tells Apple players that this is an audiobook
    ]
    for marker in markers:
        lines += [
            "[CHAPTER]",
            f"TIMEBASE=1/{rate}",
            f"START={marker.start}",
            f"END={marker.end}",
            f"title={_escape(marker.title)}",
        ]
    return "\n".join(lines) + "\n"


def _escape(value: str) -> str:
    value = " ".join(value.split())
    for character in "\\=;#":
        value = value.replace(character, "\\" + character)
    # ffmpeg takes any backslash before a line break as a continuation, even an
    # escaped one, and would swallow the next line.
    return value + " " if value.endswith("\\") else value


def _mux(audio: Path, metadata: Path, cover: Path | None, target: Path) -> None:
    inputs = ["-i", _url(audio), "-f", "ffmetadata", "-i", _url(metadata)]
    streams = ["-map", "0:a"]
    if cover is not None:
        inputs += ["-i", _url(cover)]
        streams += ["-map", "2:v:0", "-disposition:v:0", "attached_pic"]
    _run(
        "ffmpeg", "-nostdin", "-v", "error", *inputs, *streams,
        "-map_metadata", "1", "-map_chapters", "1", "-c", "copy",
        "-movflags", "+faststart", _url(target),
    )


def _url(path: Path) -> str:
    # The prefix stops ffmpeg from reading names such as "a:b.wav" as a protocol.
    return f"file:{path}"


def _run(*command: str) -> bytes:
    result = subprocess.run(command, capture_output=True)
    if result.returncode:
        raise JoinError(f"{command[0]} failed: {_text(result.stderr)}")
    return result.stdout


def _text(log: bytes) -> str:
    return log.decode("utf-8", "replace").strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m aoidos.join",
        description="Join chapter audio files into one M4B audiobook.",
    )
    parser.add_argument("book_dir", type=Path, help="folder that holds book.json")
    parser.add_argument("-o", "--output", type=Path, required=True, help="the .m4b file to write")
    parser.add_argument("--audio-dir", type=Path, help="folder with the audio (default: book_dir)")
    parser.add_argument("--cover", type=Path, help="JPEG or PNG cover image")
    parser.add_argument("--bitrate", help="AAC bitrate (default: 64k mono, 128k stereo)")
    parser.add_argument("--pause", type=float, default=DEFAULT_PAUSE, metavar="SECONDS",
                        help="silence between chapters (default: %(default)s)")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing output file")
    args = parser.parse_args(argv)
    try:
        book = load_book(args.book_dir, args.audio_dir)
        markers = join_book(
            book, args.output, cover=args.cover, bitrate=args.bitrate, pause=args.pause,
            overwrite=args.overwrite,
        )
    except JoinError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except FileNotFoundError as error:
        if error.filename not in ("ffmpeg", "ffprobe"):
            raise
        print(f"error: {error.filename} is not installed", file=sys.stderr)
        return 1
    print(f"Wrote {args.output} with {len(markers)} chapters")
    return 0


if __name__ == "__main__":
    sys.exit(main())
