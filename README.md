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
- One blank line separates paragraphs, and two mark a scene break. Single line
  breaks appear only where the book has them, such as in verse.
- Markup, page numbers, picture captions, footnotes, contents pages, copyright
  pages and Project Gutenberg's licence are left out.
- `skipped` lists whole sections that were left out, so check it if something
  seems to be missing.

Copy-protected (DRM) books can't be read, and a book made only of page images
has no text to extract.

## Read the chapters aloud

This step reads each chapter with an AI voice that runs on your own computer. It
is free and needs no account, API key or graphics card.

```sh
pip install -e '.[phonon]'
aoidos-speak my-book --chapter 1
```

The first run downloads the voice model, about 100 MB. Each chapter becomes a
WAV file beside its text, such as `001-chapter-i-down-the-rabbit-hole.wav`. Leave
out `--chapter` to read the whole book. Chapters that already have audio are
kept, so you can stop and carry on later, and `--overwrite` replaces them.

- `--voice Hugh` picks another voice. [Phonon's voices][voices] have samples to
  listen to.
- `--engine kokoro` uses the Kokoro engine instead, after
  `pip install -e '.[kokoro]'`. Its voices include `af_heart` and `bm_george`.
- Both engines are set up for English only.

[docs/voice-engines.md](docs/voice-engines.md) compares these engines with paid
ones such as ElevenLabs, with prices and measured speed.

[voices]: https://huggingface.co/gradium/phonon-voices

## Tests

```sh
pip install -e '.[dev]'
pytest
```

One test checks a real book, which is not stored here. To run it, download
[Alice's Adventures in Wonderland](https://www.gutenberg.org/ebooks/11) as an
EPUB and set `AOIDOS_ALICE_EPUB` to its path. This repository is public, so
don't commit books or API keys.
