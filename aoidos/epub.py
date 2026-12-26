"""Open an EPUB file: its metadata, reading order and table of contents."""

from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from .markup import Node, parse_html

MAX_FILE_BYTES = 50 * 1024 * 1024
COVER_SUFFIXES = {"image/jpeg": ".jpg", "image/png": ".png"}
FONT_OBFUSCATION = {
    "http://www.idpf.org/2008/embedding",
    "http://ns.adobe.com/pdf/enc#RC",
}


class EpubError(Exception):
    """The file is not an EPUB that can be read."""


@dataclass
class TocEntry:
    title: str
    path: str
    fragment: str
    depth: int


@dataclass
class Epub:
    title: str
    author: str
    language: str
    documents: list[tuple[str, Node]]  # (path, parsed page) in reading order
    toc: list[TocEntry]


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element if _local(child.tag) == name]


def _find(root: ET.Element, name: str) -> list[ET.Element]:
    return [element for element in root.iter() if _local(element.tag) == name]


def _attr(element: ET.Element, name: str) -> str:
    """Attribute by local name, so that opf:role and role are the same."""
    for key, value in element.attrib.items():
        if _local(key) == name:
            return value
    return ""


def _text(element: ET.Element) -> str:
    return " ".join("".join(element.itertext()).split())


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    declared = re.search(rb"""(?:encoding|charset)\s*=\s*["']?([\w.:-]+)""", data[:1024])
    encodings = ["utf-8-sig"]
    if declared:
        encodings.insert(0, declared.group(1).decode("ascii", "replace"))
    for encoding in encodings:
        try:
            return data.decode(encoding).lstrip("\ufeff")
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("cp1252", errors="replace")


class _Archive:
    def __init__(self, archive: zipfile.ZipFile):
        self._archive = archive
        self._names = {name.lower(): name for name in archive.namelist()}

    def has(self, path: str) -> bool:
        return path.lower() in self._names

    def read(self, path: str) -> bytes:
        # Some books disagree with themselves about upper and lower case.
        name = self._names.get(path.lower())
        if name is None:
            raise EpubError(f"The EPUB is missing a file it refers to: {path}")
        info = self._archive.getinfo(name)
        if info.file_size > MAX_FILE_BYTES:
            raise EpubError(f"A file inside the EPUB is too large to read: {path}")
        if info.flag_bits & 0x1:
            raise EpubError("The EPUB is password protected.")
        try:
            return self._archive.read(info)
        except (zipfile.BadZipFile, NotImplementedError, OSError, EOFError) as error:
            raise EpubError(f"The EPUB is damaged: {path}") from error

    def xml(self, path: str) -> ET.Element:
        try:
            return ET.fromstring(self.read(path))
        except ET.ParseError as error:
            raise EpubError(f"The EPUB is damaged: {path} is not valid XML") from error


def _resolve(base: str, href: str) -> tuple[str, str]:
    path, _, fragment = href.strip().partition("#")
    if path:
        base = posixpath.join(posixpath.dirname(base), unquote(path))
    return posixpath.normpath(base), unquote(fragment)


def _check_encryption(archive: _Archive) -> None:
    if not archive.has("META-INF/encryption.xml"):
        return
    for item in _find(archive.xml("META-INF/encryption.xml"), "EncryptedData"):
        methods = _find(item, "EncryptionMethod")
        # Scrambled fonts are normal and harmless. Anything else is DRM.
        if not methods or _attr(methods[0], "Algorithm") not in FONT_OBFUSCATION:
            raise EpubError(
                "This EPUB is copy protected (DRM), so its text can't be read."
            )


def _metadata(package: ET.Element) -> tuple[str, str, str]:
    refined: dict[tuple[str, str], str] = {}
    for meta in _find(package, "meta"):
        target = _attr(meta, "refines").lstrip("#")
        if target:
            refined[target, _attr(meta, "property")] = _text(meta)

    titles = [t for t in _find(package, "title") if _text(t)]
    main = [t for t in titles if refined.get((_attr(t, "id"), "title-type")) == "main"]
    title = _text((main or titles)[0]) if titles else ""

    creators = [c for c in _find(package, "creator") if _text(c)]

    def role(creator: ET.Element) -> str:
        return _attr(creator, "role") or refined.get((_attr(creator, "id"), "role"), "")

    authors = [c for c in creators if role(c) == "aut"]
    authors = authors or [c for c in creators if not role(c)] or creators
    names = list(dict.fromkeys(_text(c) for c in authors))

    languages = [_text(x) for x in _find(package, "language") if _text(x)]
    return title, ", ".join(names), languages[0] if languages else ""


def _nav_toc(archive: _Archive, path: str) -> list[TocEntry]:
    page = parse_html(_decode(archive.read(path)))
    navs = [node for node in page.walk() if node.tag == "nav"]
    navs = [n for n in navs if "toc" in n.kinds()] or navs[:1]
    entries: list[TocEntry] = []

    def visit(node: Node, depth: int) -> None:
        for child in node.children:
            if isinstance(child, str):
                continue
            if child.tag == "a" and child.attrs.get("href"):
                title = " ".join(child.text().split())
                entries.append(TocEntry(title, *_resolve(path, child.attrs["href"]), depth))
            else:
                visit(child, depth + (child.tag in ("ol", "ul")))

    if navs:
        visit(navs[0], -1)
    return entries


def _ncx_toc(archive: _Archive, path: str) -> list[TocEntry]:
    entries: list[TocEntry] = []

    def visit(element: ET.Element, depth: int) -> None:
        for point in _children(element, "navPoint"):
            labels = _children(point, "navLabel")
            content = _children(point, "content")
            if content and _attr(content[0], "src"):
                title = _text(labels[0]) if labels else ""
                target = _resolve(path, _attr(content[0], "src"))
                entries.append(TocEntry(title, *target, depth))
            visit(point, depth + 1)

    for nav_map in _find(archive.xml(path), "navMap"):
        visit(nav_map, 0)
    return entries


def _open_package(archive: _Archive) -> tuple[str, ET.Element, dict[str, ET.Element]]:
    """Return the package file's path, its contents and its manifest by id."""
    if not archive.has("META-INF/container.xml"):
        raise EpubError("This is not an EPUB file.")
    _check_encryption(archive)
    roots = _find(archive.xml("META-INF/container.xml"), "rootfile")
    if not roots:
        raise EpubError("The EPUB does not say where its contents are.")
    package_path = unquote(_attr(roots[0], "full-path"))
    package = archive.xml(package_path)

    manifest: dict[str, ET.Element] = {}
    for item in _find(package, "item"):
        manifest[_attr(item, "id")] = item
    return package_path, package, manifest


def _read(archive: _Archive) -> Epub:
    package_path, package, manifest = _open_package(archive)

    def path_of(item: ET.Element) -> str:
        return _resolve(package_path, _attr(item, "href"))[0]

    documents: list[tuple[str, Node]] = []
    for ref in _find(package, "itemref"):
        item = manifest.get(_attr(ref, "idref"))
        if item is None or _attr(ref, "linear") == "no":
            continue
        # The table of contents is navigation even when it is a page of the book.
        if "nav" in _attr(item, "properties").split():
            continue
        if "html" not in _attr(item, "media-type"):
            continue
        path = path_of(item)
        documents.append((path, parse_html(_decode(archive.read(path)))))
    if not documents:
        raise EpubError("The EPUB has no readable pages.")

    toc: list[TocEntry] = []
    for item in manifest.values():
        if "nav" in _attr(item, "properties").split() and archive.has(path_of(item)):
            toc = _nav_toc(archive, path_of(item))
    if not toc:
        for item in manifest.values():
            is_ncx = _attr(item, "media-type") == "application/x-dtbncx+xml"
            if is_ncx and archive.has(path_of(item)):
                toc = _ncx_toc(archive, path_of(item))

    return Epub(*_metadata(package), documents, toc)


def _read_cover(archive: _Archive) -> tuple[bytes, str] | None:
    package_path, package, manifest = _open_package(archive)
    items = [i for i in manifest.values() if "cover-image" in _attr(i, "properties").split()]
    # EPUB 2 names the cover's id in the metadata instead.
    for meta in _find(package, "meta"):
        if _attr(meta, "name") == "cover" and _attr(meta, "content") in manifest:
            items.append(manifest[_attr(meta, "content")])
    for item in items:
        suffix = COVER_SUFFIXES.get(_attr(item, "media-type"))
        path = _resolve(package_path, _attr(item, "href"))[0]
        if suffix and archive.has(path):
            return archive.read(path), suffix
    return None


def read_epub(path: str | Path) -> Epub:
    return _with_archive(path, _read)


def read_cover(path: str | Path) -> tuple[bytes, str] | None:
    """Return the cover image and its file suffix, or None if there is no JPEG or PNG."""
    return _with_archive(path, _read_cover)


def _with_archive(path: str | Path, read):
    try:
        with zipfile.ZipFile(path) as archive:
            return read(_Archive(archive))
    except zipfile.BadZipFile as error:
        raise EpubError("This is not an EPUB file.") from error
