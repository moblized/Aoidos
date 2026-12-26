"""The books in the app: what is known about each, and the worker that converts them.

Every book has a folder with its EPUB, the chapter texts, the audio so far and
``status.json``. Each step keeps its result there and is skipped when that exists,
so a book carries on where it stopped after a restart or an error.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path

from ..chapters import read_book
from ..epub import EpubError, read_cover
from ..errors import Unavailable, VoiceError
from ..join import JoinError, join_book, load_book
from ..speak import SpeakError, speak_text
from ..split import write_book
from ..voices import Checked, Phonon, Remote
from .shelf import Shelf, ShelfError

RETRY_AFTER = 60  # seconds between tries while the voice server is away
ACTIVE = ("reading", "joining", "sending")


class Removed(Exception):
    """The book was removed while it was being converted."""


class Settings:
    """What the person set up, in a file that only the app's user can read."""

    def __init__(self, path: Path) -> None:
        self._path = path
        try:
            self._data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self._data = {}

    def __getitem__(self, section: str) -> dict:
        return dict(self._data.get(section, {}))

    def save(self, section: str, values: dict) -> None:
        self._data = {**self._data, section: values}
        write_json(self._path, self._data)


def write_json(path: Path, data: dict) -> None:
    partial = path.with_name(path.name + ".part")
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
    os.replace(partial, path)


def make_remote(server: dict) -> Remote:
    return Remote(server.get("address", ""), server.get("model", ""), server.get("key", ""),
                  server.get("max_chars", 600), server.get("extra"))


def make_engine(name: str, settings: Settings):
    if name == "remote":
        return make_remote(settings["voice_server"])
    return Checked(Phonon())


class _Reporter:
    """Passes text on to an engine, counts the words and stops for a removed book."""

    def __init__(self, engine, on_words) -> None:
        self._engine = engine
        self._on_words = on_words
        self.max_chars = engine.max_chars
        self.reads_paragraphs = engine.reads_paragraphs

    @property
    def sample_rate(self) -> int:
        return self._engine.sample_rate

    def speak(self, text: str, voice: str):
        samples = self._engine.speak(text, voice)
        self._on_words(len(text.split()))
        return samples


class Library:
    def __init__(self, folder: Path, settings: Settings, engines=make_engine) -> None:
        self._folder = folder
        self._settings = settings
        self._engines = engines
        self._changed = threading.Condition()
        self._books: dict[str, dict] = {}
        folder.mkdir(parents=True, exist_ok=True)
        for path in folder.glob("*/status.json"):
            book = json.loads(path.read_text(encoding="utf-8"))
            if book["status"] in ACTIVE:  # the app stopped in the middle of it
                book["status"] = "queued"
            self._books[book["id"]] = book

    def books(self) -> list[dict]:
        """Describe every book, the newest first."""
        with self._changed:
            books = [dict(book) for book in self._books.values()]
        return sorted(books, key=lambda book: book["added"], reverse=True)

    def add(self, epub: Path, name: str, engine: str, voice: str) -> dict:
        """Split ``epub`` into chapters and queue it. The file is moved into the library."""
        content = read_book(epub)
        if not content.chapters:
            raise EpubError("No text to narrate was found in this EPUB.")
        content.title = content.title or Path(name).stem or "Untitled"
        identity = uuid.uuid4().hex
        folder = self._folder / identity
        try:
            write_book(content, folder / "chapters")
            if cover := read_cover(epub):
                (folder / f"cover{cover[1]}").write_bytes(cover[0])
            shutil.move(epub, folder / "book.epub")
            book = {
                "id": identity, "title": content.title, "author": content.author,
                "engine": engine, "voice": voice, "added": time.time(), "status": "queued",
                "error": "", "sent": False, "chapter": 0, "chapters": len(content.chapters),
                "words": sum(chapter.words for chapter in content.chapters), "words_read": 0,
                "seconds_left": None,
            }
            write_json(folder / "status.json", book)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        with self._changed:
            self._books[identity] = book
            self._changed.notify()
        return dict(book)

    def retry(self, identity: str) -> None:
        """Queue a book again that failed, is waiting, or was finished but not sent."""
        with self._changed:
            book = self._books[identity]
            if book["status"] in ("failed", "waiting") or (
                book["status"] == "done" and not book["sent"]
            ):
                self._update(book, status="queued", error="")
                self._changed.notify()

    def remove(self, identity: str) -> None:
        """Forget a book and delete the app's files of it."""
        with self._changed:
            book = self._books.pop(identity)
            # The worker may be writing there. If so, it deletes the folder when it notices.
            if book["status"] not in ACTIVE:
                shutil.rmtree(self._folder / identity, ignore_errors=True)

    def audiobook(self, identity: str) -> tuple[Path, str]:
        """Return the finished file and the book's title."""
        with self._changed:
            return self._folder / identity / "book.m4b", self._books[identity]["title"]

    def cover(self, identity: str) -> Path | None:
        with self._changed:
            return next((self._folder / self._books[identity]["id"]).glob("cover.*"), None)

    def run(self) -> None:
        """Convert queued books one after another, for as long as the app runs."""
        while True:
            self.convert(self._next())

    def _next(self) -> dict:
        with self._changed:
            while True:
                now = time.time()
                ready = [
                    book for book in self._books.values() if book["status"] == "queued"
                    or book["status"] == "waiting" and book["retry_at"] <= now
                ]
                if ready:
                    book = min(ready, key=lambda book: book["added"])
                    self._update(book, status="reading", error="")
                    return book
                self._changed.wait(timeout=RETRY_AFTER / 4)

    def convert(self, book: dict) -> None:
        folder = self._folder / book["id"]
        audiobook = folder / "book.m4b"
        try:
            if not audiobook.exists():
                self._read(book, folder)
                self._set(book, status="joining", seconds_left=None)
                cover = next(folder.glob("cover.*"), None)
                join_book(load_book(folder / "chapters", folder / "audio"), audiobook, cover=cover)
                shutil.rmtree(folder / "audio")
            shelf = self._settings["shelf"]
            send = bool(shelf.get("folder"))
            if send:
                self._set(book, status="sending")
                Shelf(shelf["address"], shelf["key"]).send(
                    audiobook, book["title"], book["author"], shelf["library"], shelf["folder"]
                )
            self._set(book, status="done", sent=send, words_read=book["words"])
        except Removed:
            shutil.rmtree(folder, ignore_errors=True)
        except Unavailable as error:
            self._stop(book, "waiting", error, retry_at=time.time() + RETRY_AFTER)
        except (VoiceError, SpeakError, JoinError, ShelfError, OSError) as error:
            self._stop(book, "failed", error)
        except Exception as error:  # a fault in one book must not end the worker
            traceback.print_exc()
            self._stop(book, "failed", f"Something went wrong: {error!r}")

    def _read(self, book: dict, folder: Path) -> None:
        manifest = json.loads((folder / "chapters" / "book.json").read_text(encoding="utf-8"))
        (folder / "audio").mkdir(exist_ok=True)
        engine = self._engines(book["engine"], self._settings)
        started = time.monotonic()
        before = words_read = 0  # words in earlier chapters, some read by an earlier run

        def on_words(count: int) -> None:
            nonlocal words_read
            words_read += count
            # The engine gets a little more or less text than the splitter counted.
            total = min(before + words_read, book["words"])
            pace = (time.monotonic() - started) / words_read
            self._set(book, save=False, words_read=total,
                      seconds_left=round(pace * (book["words"] - total)))

        for number, chapter in enumerate(manifest["chapters"], 1):
            audio = folder / "audio" / f"{Path(chapter['file']).stem}.wav"
            self._set(book, chapter=number, words_read=before + words_read)
            if audio.exists():
                before += chapter["words"]
                continue
            text = (folder / "chapters" / chapter["file"]).read_text(encoding="utf-8")
            speak_text(text, _Reporter(engine, on_words), book["voice"], audio)

    def _stop(self, book: dict, status: str, error, **values) -> None:
        try:
            self._set(book, status=status, error=str(error), seconds_left=None, **values)
        except Removed:
            shutil.rmtree(self._folder / book["id"], ignore_errors=True)

    def _set(self, book: dict, save: bool = True, **values) -> None:
        with self._changed:
            if book["id"] not in self._books:
                raise Removed
            self._update(book, save, **values)

    def _update(self, book: dict, save: bool = True, **values) -> None:
        book.update(values)
        if save:
            write_json(self._folder / book["id"] / "status.json", book)
