"""The web app: ``aoidos-app`` serves the page and converts books in the background.

It has no sign-in, so it belongs on a home network and not on the internet.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
import threading
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_file

from ..epub import EpubError
from ..errors import VoiceError
from ..speak import SpeakError, speak_text
from ..voices import Phonon, Remote
from .library import Library, Settings, make_engine, make_remote
from .shelf import Shelf, ShelfError, clean_address, file_name

ENGINES = ("phonon", "remote")
SHORTLIST = ("Old Mortlake", "Trevor", "Preston")  # voices that suit a whole book
PREVIEW = (
    "Sing, O goddess, the anger of Achilles, son of Peleus, that brought countless ills upon "
    "the Achaeans. Many a brave soul did it send hurrying down to Hades."
)
MAX_UPLOAD = 200 * 1024 * 1024


class BadRequest(Exception):
    """The request has a value that the person can correct."""


def create_app(data: Path, engines=make_engine) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD
    settings = Settings(data / "settings.json")
    library = Library(data / "books", settings, engines)
    app.extensions["library"] = library
    previewing = threading.Lock()

    @app.before_request
    def only_from_this_page():
        # Browsers don't let other sites add a header, so they can't change things here.
        if request.method not in ("GET", "HEAD") and "X-Aoidos" not in request.headers:
            return jsonify(error="This request did not come from the app's page"), 403

    @app.errorhandler(BadRequest)
    @app.errorhandler(EpubError)
    @app.errorhandler(ShelfError)
    @app.errorhandler(VoiceError)
    @app.errorhandler(SpeakError)
    def explain(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(KeyError)
    def missing(error):
        return jsonify(error="That book is no longer here"), 404

    @app.errorhandler(413)
    def too_large(error):
        return jsonify(error=f"The file is larger than {MAX_UPLOAD >> 20} MB"), 413

    @app.get("/")
    def page():
        return render_template("index.html")

    @app.get("/api/books")
    def books():
        return jsonify(library.books())

    @app.post("/api/books")
    def add():
        engine, voice = chosen_voice(request.form)
        upload = request.files.get("epub")
        if not upload:
            raise BadRequest("Choose an EPUB file first")
        with tempfile.TemporaryDirectory(dir=data) as folder:
            epub = Path(folder, "book.epub")
            upload.save(epub)
            return jsonify(library.add(epub, upload.filename or "", engine, voice)), 201

    @app.post("/api/books/<identity>/retry")
    def retry(identity):
        library.retry(identity)
        return "", 204

    @app.delete("/api/books/<identity>")
    def remove(identity):
        library.remove(identity)
        return "", 204

    @app.get("/api/books/<identity>/audiobook")
    def download(identity):
        path, title = library.audiobook(identity)
        return send_file(path.absolute(), "audio/mp4", as_attachment=True,
                         download_name=f"{file_name(title)}.m4b")

    @app.get("/api/books/<identity>/cover")
    def cover(identity):
        path = library.cover(identity)
        return send_file(path.absolute(), max_age=86400) if path else ("", 404)

    @app.get("/api/voices")
    def voices():
        """List the narrators. The voice server's are left out while it is away."""
        found = []
        server = settings["voice_server"]
        if server:
            try:
                names = make_remote(server).voices() or [Remote.default_voice]
                found += [{"engine": "remote", "name": name, "description": ""} for name in names]
            except VoiceError:
                pass
        try:
            catalog = {voice["name"]: voice["description"] for voice in Phonon.catalog()}
        except VoiceError:  # no internet connection yet
            catalog = dict.fromkeys(SHORTLIST, "")
        names = [*SHORTLIST, *sorted(set(catalog) - set(SHORTLIST))]
        found += [{"engine": "phonon", "name": name, "description": catalog.get(name, "")}
                  for name in names]
        return jsonify(found)

    @app.get("/api/preview")
    def preview():
        engine, voice = chosen_voice(request.args)
        # A voice on the voice server can change under the same name, so it is made anew.
        key = hashlib.sha256(f"{engine}/{voice}".encode()).hexdigest()[:16]
        audio = (data / "previews" / f"{key}.wav").absolute()
        with previewing:
            if engine == "remote" or not audio.exists():
                audio.parent.mkdir(exist_ok=True)
                speak_text(PREVIEW, engines(engine, settings), voice, audio)
            return send_file(audio, "audio/wav")

    @app.get("/api/settings")
    def read_settings():
        shelf, server = settings["shelf"], settings["voice_server"]
        # The keys stay on the server. The page only learns whether there is one.
        return jsonify(
            shelf={**shelf, "key": bool(shelf.get("key"))},
            voice_server={**server, "key": bool(server.get("key"))},
        )

    @app.put("/api/settings/shelf")
    def save_shelf():
        """Check the connection, then save it with the chosen or the first folder."""
        values = body()
        address, key = address_and_key(values, settings["shelf"])
        if not address:
            settings.save("shelf", {})
            return jsonify(folders=[])
        if not key:
            raise BadRequest("Enter an API key from Audiobookshelf")
        folders = Shelf(address, key).folders()
        if not folders:
            raise BadRequest("Audiobookshelf has no audiobook library that this key can see")
        wanted = values.get("folder") or settings["shelf"].get("folder")
        folder = next((f for f in folders if f.folder == wanted), folders[0])
        settings.save("shelf", {"address": address, "key": key, "library": folder.library,
                                "folder": folder.folder})
        return jsonify(folder=folder.folder, folders=[vars(f) for f in folders])

    @app.put("/api/settings/voice-server")
    def save_voice_server():
        values = body()
        address, key = address_and_key(values, settings["voice_server"])
        if not address:
            settings.save("voice_server", {})
            return jsonify(voices=[])
        try:
            extra = json.loads(values.get("extra") or "{}")
            max_chars = int(values.get("max_chars") or 600)
        except ValueError as error:
            raise BadRequest(f"Check the advanced settings: {error}") from error
        if not isinstance(extra, dict):
            raise BadRequest('The extra request fields must look like {"name": "value"}')
        if not 100 <= max_chars <= 5000:
            raise BadRequest("The text per request must be between 100 and 5000 characters")
        server = {"address": address, "key": key, "model": str(values.get("model") or ""),
                  "max_chars": max_chars, "extra": extra}
        names = make_remote(server).voices()
        settings.save("voice_server", server)
        return jsonify(voices=names)

    def chosen_voice(values) -> tuple[str, str]:
        engine, voice = values.get("engine", ""), values.get("voice", "").strip()
        if engine not in ENGINES or not voice:
            raise BadRequest("Choose a voice first")
        return engine, voice

    return app


def body() -> dict:
    values = request.get_json(silent=True)
    if not isinstance(values, dict):
        raise BadRequest("The request is not valid")
    return values


def address_and_key(values: dict, saved: dict) -> tuple[str, str]:
    """Take both from the form. An empty key means the saved one, for the same address only."""
    address, key = clean_address(str(values.get("address") or "")), str(values.get("key") or "")
    if not key and address == saved.get("address"):
        key = saved.get("key", "")
    return address, key.strip()


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="aoidos-app", description="Turn eBooks into audiobooks from a web page."
    )
    parser.add_argument("--data", type=Path, default=Path("aoidos-data"),
                        help="folder for books and settings (default: %(default)s)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="address to listen on; 0.0.0.0 lets other computers connect "
                             "(default: %(default)s)")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    import waitress

    args.data.mkdir(parents=True, exist_ok=True)
    app = create_app(args.data)
    threading.Thread(target=app.extensions["library"].run, daemon=True).start()
    print(f"Aoidos is running on http://{args.host}:{args.port}", flush=True)
    waitress.serve(app, host=args.host, port=args.port, max_request_body_size=MAX_UPLOAD + (1 << 20))


if __name__ == "__main__":
    main()
