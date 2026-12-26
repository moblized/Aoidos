"""The web app, with a stand-in voice and a stand-in Audiobookshelf server."""

import io
import json
import re
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("flask")

from aoidos.app import library as library_module
from aoidos.app.server import create_app
from aoidos.app.shelf import Folder, Shelf, ShelfError, clean_address, file_name
from aoidos.errors import Unavailable, VoiceError
from test_split import make_epub

HEADERS = {"X-Aoidos": "1"}
PNG = b"\x89PNG\r\n\x1a\n"
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


class FakeEngine:
    sample_rate = 8000
    max_chars = 400
    reads_paragraphs = False
    problem = None  # raised for text that has "Two" in it

    def __init__(self):
        self.heard = []

    def speak(self, text, voice):
        if self.problem and "Two" in text:
            raise self.problem
        self.heard.append(text)
        return [0.1] * 800


class FakeShelf(BaseHTTPRequestHandler):
    def do_GET(self):
        self.reply(json.dumps({"libraries": [
            {"id": "pod", "name": "Podcasts", "mediaType": "podcast", "folders": []},
            {"id": "lib", "name": "Books", "mediaType": "book",
             "folders": [{"id": "fol", "fullPath": "/audiobooks"}]},
        ]}).encode())

    def do_POST(self):
        self.server.posts.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
        self.reply(b"OK")

    def reply(self, body):
        status = self.server.status if self.headers["Authorization"] == "Bearer good" else 401
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeShelf)
    server.posts, server.status = [], 200
    server.address = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def engine():
    return FakeEngine()


@pytest.fixture
def app(tmp_path, engine):
    return create_app(tmp_path / "data", lambda name, settings: engine)


@pytest.fixture
def client(app, tmp_path):
    (tmp_path / "data").mkdir(exist_ok=True)
    return app.test_client()


def upload(client, tmp_path, **fields):
    epub = make_epub(
        tmp_path / "alice.epub",
        {"1.xhtml": "<h1>One</h1><p>One text.</p>", "2.xhtml": "<h1>Two</h1><p>Two text.</p>"},
        toc=[("One", "1.xhtml", []), ("Two", "2.xhtml", [])],
    )
    data = {"engine": "phonon", "voice": "Trevor", **fields}
    with open(epub or tmp_path / "alice.epub", "rb") as file:
        data["epub"] = (io.BytesIO(file.read()), "alice.epub")
    return client.post("/api/books", data=data, headers=HEADERS)


def convert_next(app):
    library = app.extensions["library"]
    library.convert(library._next())
    return library.books()[0]


def connect(client, server, key="good"):
    return client.put("/api/settings/shelf", json={"address": server.address, "key": key},
                      headers=HEADERS)


@needs_ffmpeg
def test_a_book_is_converted_and_sent(app, client, server, tmp_path, engine):
    assert connect(client, server).json["folder"] == "fol"
    assert upload(client, tmp_path).status_code == 201
    book = convert_next(app)
    assert (book["status"], book["sent"], book["error"]) == ("done", True, "")
    assert (book["title"], book["author"], book["chapters"]) == ("Alice", "Lewis Carroll", 2)
    (path, body), scan = server.posts
    assert path == "/api/upload" and scan == ("/api/libraries/lib/scan", b"")
    for name, value in [("title", "Alice"), ("author", "Lewis Carroll"),
                        ("library", "lib"), ("folder", "fol")]:
        assert f'name="{name}"\r\n\r\n{value}\r\n'.encode() in body
    made = client.get(f"/api/books/{book['id']}/audiobook").data
    assert b'filename="Alice.m4b"' in body and made in body
    assert not (tmp_path / "data" / "books" / book["id"] / "audio").exists()


@needs_ffmpeg
def test_without_audiobookshelf_the_book_can_be_sent_later(app, client, server, tmp_path, engine):
    upload(client, tmp_path)
    book = convert_next(app)
    assert (book["status"], book["sent"]) == ("done", False)
    connect(client, server)
    heard = len(engine.heard)
    client.post(f"/api/books/{book['id']}/retry", headers=HEADERS)
    assert convert_next(app)["sent"] is True
    assert len(engine.heard) == heard  # the finished file was used again


@needs_ffmpeg
def test_a_failed_book_keeps_its_finished_chapters(app, client, tmp_path, engine):
    upload(client, tmp_path)
    engine.problem = VoiceError("broken")
    book = convert_next(app)
    assert (book["status"], book["error"], book["chapter"]) == ("failed", "broken", 2)
    engine.problem = None
    client.post(f"/api/books/{book['id']}/retry", headers=HEADERS)
    assert convert_next(app)["status"] == "done"
    assert sum("One text" in text for text in engine.heard) == 1


def test_a_book_waits_for_an_absent_voice_server(app, client, tmp_path, engine, monkeypatch):
    upload(client, tmp_path, engine="remote", voice="storyteller")
    engine.problem = Unavailable("off")
    monkeypatch.setattr(library_module, "RETRY_AFTER", 0)
    assert convert_next(app)["status"] == "waiting"
    engine.problem = VoiceError("broken")
    assert convert_next(app)["status"] == "failed"  # it was tried again by itself


def test_a_restart_resumes_an_interrupted_book(app, client, tmp_path, engine):
    upload(client, tmp_path)
    app.extensions["library"]._next()  # marks the book as being read
    again = create_app(tmp_path / "data", lambda name, settings: engine)
    assert again.extensions["library"].books()[0]["status"] == "queued"


def test_removing_a_book_stops_it_and_deletes_its_files(app, client, tmp_path, engine):
    identity = upload(client, tmp_path).json["id"]
    library = app.extensions["library"]
    book = library._next()
    client.delete(f"/api/books/{identity}", headers=HEADERS)
    library.convert(book)
    assert library.books() == [] and engine.heard == []
    assert not (tmp_path / "data" / "books" / identity).exists()


def test_a_file_that_is_not_an_epub_is_explained(client):
    data = {"engine": "phonon", "voice": "Trevor", "epub": (io.BytesIO(b"hello"), "a.epub")}
    reply = client.post("/api/books", data=data, headers=HEADERS)
    assert (reply.status_code, reply.json["error"]) == (400, "This is not an EPUB file.")
    assert client.get("/api/books").json == []


def test_other_sites_cannot_change_anything(client, tmp_path):
    assert client.post("/api/books").status_code == 403
    assert client.put("/api/settings/shelf", json={"address": ""}).status_code == 403


def test_keys_are_not_shown_and_do_not_follow_to_a_new_address(client, server):
    connect(client, server)
    assert client.get("/api/settings").json["shelf"]["key"] is True
    assert connect(client, server, key="").status_code == 200  # keeps the saved key
    reply = client.put("/api/settings/shelf", json={"address": "http://elsewhere.test", "key": ""},
                       headers=HEADERS)
    assert (reply.status_code, reply.json["error"]) == (400, "Enter an API key from Audiobookshelf")


def test_a_wrong_key_is_explained_and_not_saved(client, server):
    assert "did not accept the API key" in connect(client, server, key="bad").json["error"]
    assert client.get("/api/settings").json["shelf"] == {"key": False}


def test_a_preview_is_made_once_for_a_built_in_voice(client, engine):
    for _ in range(2):
        reply = client.get("/api/preview?engine=phonon&voice=Trevor")
        assert reply.data.startswith(b"RIFF")
    assert len(engine.heard) == 1


def test_shelf_lists_only_book_libraries(server):
    assert Shelf(server.address, "good").folders() == [Folder("lib", "fol", "Books", "/audiobooks")]


def test_shelf_explains_a_book_that_is_already_there(server, tmp_path):
    server.status = 409
    (tmp_path / "book.m4b").write_bytes(b"audio")
    with pytest.raises(ShelfError, match="already has this book"):
        Shelf(server.address, "good").send(tmp_path / "book.m4b", "Alice", "", "lib", "fol")


def test_shelf_that_is_switched_off_is_explained():
    with pytest.raises(ShelfError, match="can't be reached"):
        Shelf("http://127.0.0.1:9", "good").folders()


def test_addresses_and_file_names_are_tidied():
    assert clean_address(" nas:30067/ ") == "http://nas:30067"
    assert file_name('What? "A/B": the end.') == "What A B the end"
    assert file_name("???") == "audiobook"
