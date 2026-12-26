"""Send a finished audiobook to an Audiobookshelf server over its web API."""

from __future__ import annotations

import http.client
import json
import re
import secrets
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

BLOCK = 1 << 20


class ShelfError(Exception):
    """Audiobookshelf can't be reached or did not accept what was asked."""


@dataclass(frozen=True)
class Folder:
    """A folder of an Audiobookshelf library that can receive books."""

    library: str
    folder: str
    name: str
    path: str


class Shelf:
    def __init__(self, address: str, key: str) -> None:
        self._address = clean_address(address)
        self._key = key

    def folders(self) -> list[Folder]:
        """List the folders of every audiobook library. Podcast libraries are left out."""
        try:
            libraries = json.loads(self._request("GET", "/api/libraries"))["libraries"]
            return [
                Folder(library["id"], folder["id"], library["name"], folder["fullPath"])
                for library in libraries if library["mediaType"] == "book"
                for folder in library["folders"]
            ]
        except (ValueError, KeyError, TypeError) as error:
            raise ShelfError(f"{self._address} does not answer like Audiobookshelf") from error

    def send(self, audiobook: Path, title: str, author: str, library: str, folder: str) -> None:
        """Upload ``audiobook``, then have the library scanned so that it shows up."""
        fields = {"title": title, "author": author, "library": library, "folder": folder}
        boundary = secrets.token_hex(16)
        head = "".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            for name, value in fields.items()
        )
        head += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="0"; '
            f'filename="{file_name(title)}.m4b"\r\nContent-Type: audio/mp4\r\n\r\n'
        )
        start, end = head.encode(), f"\r\n--{boundary}--\r\n".encode()

        def body():  # a long book has hundreds of megabytes, so it is never held in memory
            yield start
            with audiobook.open("rb") as file:
                while block := file.read(BLOCK):
                    yield block
            yield end

        self._request("POST", "/api/upload", body(), {
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(start) + audiobook.stat().st_size + len(end)),
        })
        try:
            self._request("POST", f"/api/libraries/{library}/scan", b"")
        except ShelfError:
            pass  # only admins may scan, and Audiobookshelf also watches its folders itself

    def _request(self, method: str, path: str, data=None, headers=None) -> bytes:
        headers = {"Authorization": f"Bearer {self._key}", **(headers or {})}
        try:
            request = urllib.request.Request(self._address + path, data, headers, method=method)
            with urllib.request.urlopen(request, timeout=300) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            raise ShelfError(_explain(error)) from error
        except (OSError, http.client.HTTPException, ValueError) as error:
            raise ShelfError(f"Audiobookshelf can't be reached at {self._address}: {error}") from error


def _explain(error: urllib.error.HTTPError) -> str:
    if error.code == 401:
        return "Audiobookshelf did not accept the API key"
    if error.code == 409:
        return "Audiobookshelf already has this book"
    details = error.read().decode("utf-8", "replace").strip()[:300]
    if error.code == 403:
        # It also answers this for a book that is there, if the user may not change books.
        return ("Audiobookshelf did not allow this. The API key's user may lack the upload "
                f"permission, or the book may already be there ({details or error.reason})")
    return f"Audiobookshelf answered with error {error.code}: {details or error.reason}"


def clean_address(address: str) -> str:
    """Accept an address the way people type it, such as ``nas:30067/``."""
    address = address.strip().rstrip("/")
    return address if not address or "://" in address else f"http://{address}"


def file_name(title: str) -> str:
    """Make a file name from a title that every file system and web form accepts."""
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]+', " ", title)
    return " ".join(name.split())[:120].strip(" .") or "audiobook"
