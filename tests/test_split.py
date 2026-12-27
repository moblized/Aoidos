"""Tests use small books built here, with text from public domain works."""

import json
import os
import zipfile

import pytest

from aoidos.chapters import read_book
from aoidos.epub import EpubError, read_cover
from aoidos.markup import extract_blocks, parse_html
from aoidos.split import main

CONTAINER = """<?xml version="1.0"?>
<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">
<rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>"""

ALICE = "<dc:title>Alice</dc:title><dc:creator>Lewis Carroll</dc:creator><dc:language>en</dc:language>"


def make_epub(path, pages, toc=(), metadata=ALICE, ncx=False, spine=None, extra=None):
    """pages: {file name: body}. toc: nested (title, href, children) entries."""

    def nav(entries):
        items = "".join(
            f'<li><a href="{href}">{title}</a>{nav(inside) if inside else ""}</li>'
            for title, href, inside in entries
        )
        return f"<ol>{items}</ol>"

    def points(entries):
        return "".join(
            f"<navPoint><navLabel><text>{title}</text></navLabel>"
            f'<content src="{href}"/>{points(inside)}</navPoint>'
            for title, href, inside in entries
        )

    items = "".join(
        f'<item id="{name}" href="{name}" media-type="application/xhtml+xml"/>'
        for name in pages
    )
    files = {}
    if toc and ncx:
        items += '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
        files["OEBPS/toc.ncx"] = (
            '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/">'
            f"<navMap>{points(toc)}</navMap></ncx>"
        )
    elif toc:
        items += '<item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
        files["OEBPS/nav.xhtml"] = f'<html><nav epub:type="toc">{nav(toc)}</nav></html>'
    refs = "".join(f'<itemref idref="{name}"/>' for name in spine or pages)
    files["OEBPS/book.opf"] = (
        '<package xmlns="http://www.idpf.org/2007/opf" xmlns:opf="http://www.idpf.org/2007/opf"'
        ' xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<metadata>{metadata}</metadata><manifest>{items}</manifest><spine>{refs}</spine></package>"
    )
    for name, body in pages.items():
        files[f"OEBPS/{name}"] = (
            f'<?xml version="1.0" encoding="utf-8"?><html><head><title>x</title></head><body>{body}</body></html>'
        )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("META-INF/container.xml", CONTAINER)
        for name, content in (files | (extra or {})).items():
            archive.writestr(name, content)
    return path


def texts(source):
    return [block.text for block in extract_blocks(parse_html(source)) if block.text]


def summary(book):
    return [(chapter.title, chapter.text) for chapter in book.chapters]


@pytest.mark.parametrize("ncx", [False, True])
def test_reading_order_comes_from_the_spine(tmp_path, ncx):
    pages = {"b.xhtml": "<h2>Chapter 2</h2><p>Second.</p>", "a.xhtml": "<h2>Chapter 1</h2><p>First.</p>"}
    toc = [("Chapter 1", "a.xhtml", []), ("Chapter 2", "b.xhtml", [])]
    path = make_epub(tmp_path / "x.epub", pages, toc, ncx=ncx, spine=["a.xhtml", "b.xhtml"])
    book = read_book(path)
    assert (book.title, book.author, book.language) == ("Alice", "Lewis Carroll", "en")
    assert summary(book) == [("Chapter 1", "First."), ("Chapter 2", "Second.")]


def test_several_chapters_in_one_page_and_one_chapter_over_two_pages(tmp_path):
    pages = {
        "a.xhtml": '<h2><a id="c1"/>Chapter 1</h2><p>One.</p><h2 id="c2">Chapter 2</h2><p>Two.</p>',
        "b.xhtml": "<p>Still two.</p>",
    }
    toc = [("Chapter 1", "a.xhtml#c1", []), ("Chapter 2", "a.xhtml#c2", [])]
    book = read_book(make_epub(tmp_path / "x.epub", pages, toc))
    assert summary(book) == [("Chapter 1", "One."), ("Chapter 2", "Two.\n\nStill two.")]


def test_parts_open_into_chapters_but_chapters_keep_their_sections(tmp_path):
    pages = {
        "p1.xhtml": "<h1>Part One</h1><p>An epigraph.</p>",
        "a.xhtml": '<h2>Chapter 1</h2><p>One.</p><h3 id="s">A section</h3><p>More.</p>',
        "p2.xhtml": "<h1>Part Two</h1>",
        "b.xhtml": "<h2>Chapter 2</h2><p>Two.</p>",
    }
    toc = [
        ("Part One", "p1.xhtml", [("Chapter 1", "a.xhtml", [("A section", "a.xhtml#s", [])])]),
        ("Part Two", "p2.xhtml", [("Chapter 2", "b.xhtml", [])]),
    ]
    book = read_book(make_epub(tmp_path / "x.epub", pages, toc))
    assert [(c.title, c.part) for c in book.chapters] == [("Chapter 1", "Part One"), ("Chapter 2", "Part Two")]
    assert book.chapters[0].text == "One.\n\nA section\n\nMore."
    assert book.chapters[0].narration.startswith("Part One\n\nAn epigraph.\n\nChapter 1\n\nOne.")
    assert book.chapters[1].narration == "Part Two\n\nChapter 2\n\nTwo."


def test_front_matter_contents_and_licence_are_left_out_and_reported(tmp_path):
    links = "".join(f'<p><a href="a.xhtml#{n}">Chapter {n}</a></p>' for n in "123")
    pages = {
        "t.xhtml": f'<section id="pg-header"><p>Licence.</p></section><h1>Alice</h1><p>by Lewis Carroll</p>{links}',
        "p.xhtml": "<h2>Preface</h2><p>Dear reader.</p>",
        "a.xhtml": "<h2>Chapter 1</h2><p>One.</p><p>*** END OF THE PROJECT GUTENBERG EBOOK ALICE ***</p><p>Terms.</p>",
        "c.xhtml": "<h2>Copyright</h2><p>All rights.</p>",
    }
    toc = [("Alice", "t.xhtml", []), ("Preface", "p.xhtml", []), ("Chapter 1", "a.xhtml", []), ("Copyright", "c.xhtml", [])]
    book = read_book(make_epub(tmp_path / "x.epub", pages, toc))
    assert summary(book) == [("Preface", "Dear reader."), ("Chapter 1", "One.")]
    assert [(s.title, s.reason) for s in book.skipped] == [("Alice", "title page or front matter")]


def test_without_a_table_of_contents_headings_are_used(tmp_path):
    pages = {"a.xhtml": "<h1>Alice</h1><h2>I</h2><p>One.</p><h2>II</h2><p>Two.</p>"}
    assert summary(read_book(make_epub(tmp_path / "x.epub", pages))) == [("I", "One."), ("II", "Two.")]


def test_fuller_heading_on_the_page_becomes_the_title(tmp_path):
    pages = {"a.xhtml": "<h2>CHAPTER I.</h2><h3>The Storm</h3><p>Rain.</p>"}
    book = read_book(make_epub(tmp_path / "x.epub", pages, [("The Storm", "a.xhtml", [])]))
    assert summary(book) == [("Chapter I: The Storm", "Rain.")]


def test_parts_listed_beside_their_chapters(tmp_path):
    pages = {"a.xhtml": '<h2>Book the First</h2><h2 id="c">Chapter 1</h2><p>One.</p>',
             "b.xhtml": '<h2>Book the Second</h2><h2 id="c">Chapter 1</h2><p>Two.</p>'}
    toc = [("Book the First", "a.xhtml", []), ("Chapter 1", "a.xhtml#c", []),
           ("Book the Second", "b.xhtml", []), ("Chapter 1", "b.xhtml#c", [])]
    book = read_book(make_epub(tmp_path / "x.epub", pages, toc))
    assert [(c.part, c.narration) for c in book.chapters] == [
        ("Book the First", "Book the First\n\nChapter 1\n\nOne."),
        ("Book the Second", "Book the Second\n\nChapter 1\n\nTwo."),
    ]


def test_chapters_listed_inside_another_chapter(tmp_path):
    """The Age of Fable, Project Gutenberg book 3327, is listed like this."""
    names = ["Chapter VI", "PYTHON", "DAPHNE", "Chapter VII", "MYRMIDONS", "Chapter VIII", "ECHO", "Epilogue"]
    depths = [1, 1, 2, 0, 1, 1, 2, 0]
    page = "".join(f'<h2 id="n{i}">{name}</h2><p>Text {i}.</p>' for i, name in enumerate(names))

    def nest(start, depth):
        """Entries at this depth from start, each with the deeper ones after it."""
        entries, i = [], start
        while i < len(names) and depths[i] >= depth:
            inside, following = nest(i + 1, depths[i] + 1)
            entries.append((names[i], f"a.xhtml#n{i}", inside))
            i = following
        return entries, i

    book = read_book(make_epub(tmp_path / "x.epub", {"a.xhtml": page}, nest(0, 0)[0]))
    assert [c.title for c in book.chapters] == ["Chapter VI", "Chapter VII", "Chapter VIII", "Epilogue"]
    assert book.chapters[0].text == "Text 0.\n\nPYTHON\n\nText 1.\n\nDAPHNE\n\nText 2."
    assert book.chapters[2].text == "Text 5.\n\nECHO\n\nText 6."


def test_a_section_too_long_for_one_chapter_is_divided_at_its_headings(tmp_path):
    tale = f"<p>{'word ' * 11_000}</p>"
    body = f"<h1>Legends</h1><h1>Introduction</h1><p>{'hear ' * 25}</p>"
    body += "".join(f"<h5>{name}</h5>{tale}" for name in ("Orlando", "Rinaldo", "Ogier"))
    toc = [("Legends Introduction", "a.xhtml", [])]
    book = read_book(make_epub(tmp_path / "x.epub", {"a.xhtml": body}, toc))
    assert [c.title for c in book.chapters] == ["Legends Introduction", "Orlando", "Rinaldo", "Ogier"]


def test_a_part_that_shares_a_page_with_its_first_chapter(tmp_path):
    pages = {
        "a.xhtml": "<h1>King Arthur</h1><h2>Chapter I</h2><p>One.</p>",
        "b.xhtml": "<h2>Chapter II</h2><p>Two.</p>",
        "c.xhtml": "<h2>Glossary</h2><p>Words.</p>",
    }
    toc = [("King Arthur", "a.xhtml", []), ("Chapter II", "b.xhtml", []), ("Glossary", "c.xhtml", [])]
    book = read_book(make_epub(tmp_path / "x.epub", pages, toc))
    assert [(c.title, c.part) for c in book.chapters] == [("Chapter I", "King Arthur"), ("Chapter II", "King Arthur")]
    assert book.chapters[0].narration == "King Arthur\n\nChapter I\n\nOne."


def test_containers_with_other_names_are_read_aloud(tmp_path):
    pages = {
        "a.xhtml": '<h1>Story I. Perseus</h1><h2 id="p">Part I</h2><p>One.</p>',
        "b.xhtml": '<h1>Story II. Theseus</h1><h2 id="p">Part I</h2><p>Two.</p>',
    }
    toc = [
        ("Story I. Perseus", "a.xhtml", [("Part I", "a.xhtml#p", [])]),
        ("Story II. Theseus", "b.xhtml", [("Part I", "b.xhtml#p", [])]),
    ]
    book = read_book(make_epub(tmp_path / "x.epub", pages, toc))
    assert book.chapters[0].narration == "Story I. Perseus\n\nPart I\n\nOne."
    assert book.chapters[1].narration == "Story II. Theseus\n\nPart I\n\nTwo."


def test_bracketed_footnotes_are_left_out(tmp_path):
    body = (
        "<h2>Chapter 1</h2><p>Jupiter (Zeus [Footnote: Greek.]) ruled.</p>"
        "<p>[Footnote: Gray says:</p><p>Enchanting shell!]</p><p>On [he] went.</p>"
    )
    book = read_book(make_epub(tmp_path / "x.epub", {"a.xhtml": body}, [("Chapter 1", "a.xhtml", [])]))
    assert book.chapters[0].text == "Jupiter (Zeus) ruled.\n\nOn [he] went."


def test_a_preface_missing_from_the_contents_is_kept(tmp_path):
    preface = "word " * 150
    pages = {
        "t.xhtml": f"<h1>Alice</h1><p>by Lewis Carroll</p><h2>PREFACE.</h2><p>{preface}</p>",
        "a.xhtml": "<h2>Chapter 1</h2><p>One.</p>",
    }
    toc = [("Alice", "t.xhtml", []), ("Chapter 1", "a.xhtml", [])]
    book = read_book(make_epub(tmp_path / "x.epub", pages, toc))
    assert [c.title for c in book.chapters] == ["Preface.", "Chapter 1"]
    assert [s.words for s in book.skipped] == [4]


def test_a_story_named_after_the_book_is_kept(tmp_path):
    pages = {"a.xhtml": f"<h2>Alice</h2><p>{'word ' * 150}</p>", "b.xhtml": "<h2>Other</h2><p>Two.</p>"}
    toc = [("Alice", "a.xhtml", []), ("Other", "b.xhtml", [])]
    book = read_book(make_epub(tmp_path / "x.epub", pages, toc))
    assert [c.title for c in book.chapters] == ["Alice", "Other"]


def test_notes_marked_with_symbols_are_left_out(tmp_path):
    pages = {"a.xhtml": "<h2>Chapter 1</h2><p>The Town-Ho,* was seen.</p><p>*An old cry.</p><p>On.</p>"}
    book = read_book(make_epub(tmp_path / "x.epub", pages, [("Chapter 1", "a.xhtml", [])]))
    assert book.chapters[0].text == "The Town-Ho, was seen.\n\nOn."


def test_only_authors_are_credited(tmp_path):
    metadata = (
        '<dc:title>T</dc:title><dc:creator id="a">Ann</dc:creator><dc:creator opf:role="aut">Bo</dc:creator>'
        '<dc:creator opf:role="ill">Cy</dc:creator><meta refines="#a" property="role">aut</meta>'
    )
    book = read_book(make_epub(tmp_path / "x.epub", {"a.xhtml": "<p>Hi.</p>"}, metadata=metadata))
    assert book.author == "Ann, Bo"


@pytest.mark.parametrize(
    "source, expected",
    [
        ('<p>Down <span class="pagenum">[Pg 3]</span>the hole</p>', ["Down the hole"]),
        ('<p>Down <a id="page_12">12</a>the hole</p>', ["Down the hole"]),
        ('<p>Down<span epub:type="pagebreak" title="4">4</span> the hole</p>', ["Down the hole"]),
        ('<p>Down.<a href="#n1">[1]</a> Up.<sup><a href="n.xhtml#n2">2</a></sup></p>', ["Down. Up."]),
        ('<p>Down.</p><aside epub:type="footnote"><p>A note.</p></aside>', ["Down."]),
        ('<h2><a href="toc.xhtml#c1">1</a></h2>', ["1"]),
        ("<p>x<sup>2</sup> in 1865 &amp; caf&eacute;&nbsp;s</p>", ["x2 in 1865 & café s"]),
        ("<p>rab\u00adbit <i>very</i>\n  <b>late</b>!</p>", ["rabbit very late!"]),
        ('<p><img alt="A"/>lice <img alt="A rabbit"/>sat</p>', ["Alice sat"]),
        ("<p>How doth<br/>the little</p>", ["How doth\nthe little"]),
        ("<style>p{}</style><script>x()</script><p hidden=''>no</p><p>yes</p>", ["yes"]),
        ("<div>Loose <p>inner</p> tail</div>", ["Loose", "inner", "tail"]),
        ("<table><tr><td>a</td><td>b</td></tr></table>", ["a b"]),
        ('<h2><span class="caption">A horse.</span><br/>CHAPTER II.</h2>', ["CHAPTER II."]),
    ],
)
def test_text_is_clean(source, expected):
    assert texts(source) == expected


def test_scene_breaks_are_two_blank_lines(tmp_path):
    pages = {"a.xhtml": "<h2>Chapter 1</h2><p>One.</p><p>* * *</p><hr/><p>Two.</p>"}
    book = read_book(make_epub(tmp_path / "x.epub", pages, [("Chapter 1", "a.xhtml", [])]))
    assert book.chapters[0].text == "One.\n\n\nTwo."


def one_chapter(tmp_path, body):
    path = make_epub(tmp_path / "x.epub", {"a.xhtml": body}, [("Chapter 1", "a.xhtml", [])])
    return read_book(path).chapters[0].text


def test_verse_with_a_paragraph_for_every_line(tmp_path):
    """Made-up lines, in the markup of a printed verse translation."""
    lines = [
        ("Indent", "The river woke"),
        ("", "and sang."),
        ("Source", "10"),
        ("", "It ran"),
        ("Indent1", "“Stay!” she called."),
        ("Source", "20"),
        ("Indent", "The hills"),
        ("", "were still."),
        ("Source", "30"),
    ]
    body = "<h2>Chapter 1</h2><p class='chapterText'>Prose.</p><p class='spaceBreak'></p><div>"
    for kind, text in lines:
        name = "extractSource" if kind == "Source" else f"extractVerse{kind}"
        body += f'<p class="{name}">{text}</p>'
    assert one_chapter(tmp_path, body + "</div><p>In 1900,</p><p>1900</p>") == (
        "Prose.\n\n\nThe river woke\nand sang.\nIt ran\n“Stay!” she called.\n\n"
        "The hills\nwere still.\n\nIn 1900,\n\n1900"
    )


def test_stanzas_with_a_paragraph_for_every_line(tmp_path):
    body = "<h2>Chapter 1</h2><div class='poem'>"
    body += "<div class='stanza'><p>One</p><p>two</p></div><div class='stanza'><p>three</p><p>four</p></div></div>"
    assert one_chapter(tmp_path, body) == "One\ntwo\n\nthree\nfour"


def test_whole_stanzas_stay_apart(tmp_path):
    body = "<h2>Chapter 1</h2><p class='verse'>One<br/>two</p><p class='verse'>three<br/>four</p>"
    assert one_chapter(tmp_path, body) == "One\ntwo\n\nthree\nfour"


def test_an_opening_list_of_titles_is_used_to_find_them(tmp_path):
    """The second title is formatted like a line of verse, as in the real book."""
    body = (
        "<h2>Chapter 1</h2><p>The river The hill and the moon A long sleep</p><div>"
        "<p class='extractHead'>The river</p><p class='extractVerse'>It ran.</p>"
        "<p class='extractVerse'>The hill and the moon</p><p class='extractVerse'>They rose.</p>"
        "<p class='extractHead'>A long sleep</p><p class='extractVerse'>All slept.</p></div>"
    )
    assert one_chapter(tmp_path, body) == (
        "The river\n\nIt ran.\n\n\nThe hill and the moon\n\nThey rose.\n\n\nA long sleep\n\nAll slept."
    )


def test_endnotes_that_link_back_to_the_text_are_left_out(tmp_path):
    body = (
        "<h2>Chapter 1</h2><p><sup><a href='#n1' id='m1'>1</a></sup> Opening.</p>"
        "<p>The end.<sup><a href='#n2' id='m2'>2</a></sup></p><h3>Notes</h3>"
        "<p class='x'><sup><a href='#m1' id='n1'>1</a></sup> A source.</p>"
        "<p class='x'><sup><a href='#m2' id='n2'>2</a></sup> Another.</p>"
    )
    assert one_chapter(tmp_path, body) == "Opening.\n\nThe end."


def test_captions_are_left_out_but_large_first_letters_are_kept(tmp_path):
    body = (
        "<h2>Chapter 1</h2><p><span class='cap'>T</span>hey rode.</p>"
        "<p class='figcap'>Figure 1. A horse.</p><p class='figcaps'>Map 1.</p><p class='tabcap'>Table 1.</p>"
    )
    assert one_chapter(tmp_path, body) == "They rode."


def test_a_title_that_differs_slightly_from_the_contents_is_not_repeated(tmp_path):
    pages = {"a.xhtml": "<h1>2</h1><h1>The Voyage of the Heron and the Founding of a Harbour</h1><p>They sailed.</p>"}
    toc = [("2 The Voyage of the Heron and Founding of a Harbour", "a.xhtml", [])]
    book = read_book(make_epub(tmp_path / "x.epub", pages, toc))
    assert summary(book) == [("2 The Voyage of the Heron and Founding of a Harbour", "They sailed.")]


def test_reference_sections_are_left_out(tmp_path):
    names = ["Chapter 1", "Appendix I", "List of Boxes", "List of Abbreviations", "Select Bibliography"]
    pages = {f"{i}.xhtml": f"<h2>{name}</h2><p>Text.</p>" for i, name in enumerate(names)}
    toc = [(name, f"{i}.xhtml", []) for i, name in enumerate(names)]
    book = read_book(make_epub(tmp_path / "x.epub", pages, toc))
    assert [c.title for c in book.chapters] == ["Chapter 1"]
    assert [s.title for s in book.skipped] == names[1:]


def test_copy_protection_is_explained(tmp_path):
    def encryption(algorithm):
        return {
            "META-INF/encryption.xml": f'<encryption><EncryptedData><EncryptionMethod Algorithm="{algorithm}"/>'
            "</EncryptedData></encryption>"
        }

    pages = {"a.xhtml": "<p>Hi.</p>"}
    protected = make_epub(tmp_path / "a.epub", pages, extra=encryption("http://www.w3.org/2001/04/xmlenc#aes128-cbc"))
    with pytest.raises(EpubError, match="DRM"):
        read_book(protected)
    fonts = make_epub(tmp_path / "b.epub", pages, extra=encryption("http://www.idpf.org/2008/embedding"))
    assert read_book(fonts).chapters


def test_command_writes_numbered_files_and_book_json(tmp_path, capsys):
    pages = {"a.xhtml": "<h2>Down the Rabbit-Hole</h2><p>“Oh dear!”</p>"}
    path = make_epub(tmp_path / "x.epub", pages, [("Down the Rabbit-Hole", "a.xhtml", [])])
    out = tmp_path / "out"
    assert main([str(path), str(out)]) == 0
    details = json.loads((out / "book.json").read_text(encoding="utf-8"))
    assert (details["title"], details["author"]) == ("Alice", "Lewis Carroll")
    assert details["chapters"] == [
        {"title": "Down the Rabbit-Hole", "file": "001-down-the-rabbit-hole.txt", "part": "", "words": 5}
    ]
    text = (out / "001-down-the-rabbit-hole.txt").read_text(encoding="utf-8")
    assert text == "Down the Rabbit-Hole\n\n“Oh dear!”\n"

    # A second run must not mix two books or overwrite edits.
    assert main([str(path), str(out)]) == 1
    assert "not an empty folder" in capsys.readouterr().err


def test_a_very_long_chapter_is_a_warning(tmp_path, capsys):
    path = make_epub(tmp_path / "x.epub", {"a.xhtml": f"<h2>Tale</h2><p>{'word ' * 30_000}</p>"})
    assert main([str(path), str(tmp_path / "out")]) == 0
    assert "'Tale' is very long" in capsys.readouterr().err


def test_a_file_that_is_not_an_epub_is_an_error_not_a_crash(tmp_path, capsys):
    path = tmp_path / "x.epub"
    path.write_text("hello")
    assert main([str(path), str(tmp_path / "out")]) == 1
    assert "not an EPUB" in capsys.readouterr().err


@pytest.mark.skipif("AOIDOS_ALICE_EPUB" not in os.environ, reason="needs a downloaded book")
def test_alice_from_project_gutenberg():
    """Book 11 at gutenberg.org, which is not stored here. See the README."""
    book = read_book(os.environ["AOIDOS_ALICE_EPUB"])
    assert (book.title, book.author) == ("Alice's Adventures in Wonderland", "Lewis Carroll")
    assert len(book.chapters) == 12
    assert "Down the Rabbit-Hole" in book.chapters[0].title
    assert book.chapters[0].text.startswith("Alice was beginning to get very tired")
    assert book.chapters[-1].text.endswith("the happy summer days.\n\nTHE END")
    assert "Gutenberg" not in "".join(chapter.text for chapter in book.chapters)


@pytest.mark.parametrize("item, meta", [
    ('<item id="c" href="c.jpg" media-type="image/jpeg" properties="cover-image"/>', ""),
    ('<item id="c" href="c.jpg" media-type="image/jpeg"/>', '<meta name="cover" content="c"/>'),
    ("", ""),
])
def test_cover(tmp_path, item, meta):
    make_epub(tmp_path / "a.epub", {"1.xhtml": "<p>Text.</p>"}, metadata=ALICE + meta)
    path = tmp_path / "b.epub"
    with zipfile.ZipFile(tmp_path / "a.epub") as old, zipfile.ZipFile(path, "w") as new:
        for name in old.namelist():
            new.writestr(name, old.read(name).replace(b"<manifest>", b"<manifest>" + item.encode()))
        new.writestr("OEBPS/c.jpg", b"picture")
    assert read_cover(path) == ((b"picture", ".jpg") if item else None)
