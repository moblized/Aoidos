# Aoidos

Turns eBooks into audiobooks with AI.

## Split a book into chapters

This step reads an EPUB and writes its chapters, in reading order, as plain
text ready for narration. It needs Python 3.10 or later and nothing else.

```sh
pip install -e .
aoidos-split book.epub my-book
```

`my-book` must be a new or empty folder. It receives one text file per chapter
and a `book.json` that lists them in order:

```json
{
  "title": "Alice's Adventures in Wonderland",
  "author": "Lewis Carroll",
  "language": "en",
  "chapters": [
    {
      "title": "CHAPTER I. Down the Rabbit-Hole",
      "file": "001-chapter-i-down-the-rabbit-hole.txt",
      "part": "",
      "words": 2146
    }
  ],
  "skipped": [{"title": "Contents", "words": 71, "reason": "not narrated"}]
}
```

- `author` holds several names joined with a comma.
- Each text file holds everything to read aloud: the part's heading if a new
  part starts there, then the chapter title, then the text.
- One blank line separates paragraphs and stanzas. Two mark a scene break or come
  before a section title. Single line breaks appear only inside verse and where
  the book has them.
- Markup, page numbers, line numbers, picture captions, footnotes, endnotes, contents
  pages, lists, appendices, bibliographies, glossaries, indexes, copyright pages and
  Project Gutenberg's licence are left out.
- A section of more than 30,000 words, about three hours of audio, is divided at
  the headings inside it. If it has none, the command prints a warning.
- `skipped` lists whole sections that were left out, so check it if something
  seems to be missing.

Copy-protected (DRM) books can't be read, and a book made only of page images
has no text to extract.

## Tests

```sh
pip install -e '.[dev]'
pytest
```

One test checks a real book, which is not stored here. To run it, download
[Alice's Adventures in Wonderland](https://www.gutenberg.org/ebooks/11) as an
EPUB and set `AOIDOS_ALICE_EPUB` to its path. This repository is public, so
don't commit books or API keys.
