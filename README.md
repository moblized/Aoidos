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

## Read the chapters aloud

This step reads each chapter with an AI voice. Google's Gemini reads by default
and Google charges your account for it. If Gemini can't be used, the free Phonon
engine takes over.

```sh
pip install -e '.[gemini,phonon]'
export GEMINI_API_KEY=...   # from https://aistudio.google.com/apikey
aoidos-speak my-book --chapter 1
```

Never commit the key, because this repository is public. Without a key, Phonon
reads everything, which is free and needs no account or graphics card.

Each chapter becomes a WAV file beside its text, such as
`001-chapter-i-down-the-rabbit-hole.wav`. Leave out `--chapter` to read the whole
book. Chapters that already have audio are kept, so you can stop and carry on
later, and `--overwrite` replaces them. The first run downloads the models: about
100 MB for Phonon and 150 MB for the check described below.

- **When Gemini's credits run out**, Phonon reads that chapter again from its
  start and then the rest of the book, so the voice never changes within a
  chapter. The output names the engine for every chapter. To redo one with Gemini
  later, use `--chapter N --overwrite`. `--fallback none` stops instead.
- **When Gemini's daily limit is used up**, the command stops. Run it again the
  next day to carry on with the same voice.
- **Gemini sometimes skips or repeats a passage**, so speech recognition on your
  computer compares each passage with the text. A flawed one is requested up to
  two more times, which Google charges for, and a warning shows if it stays
  flawed.
- The default voice is `storyteller-12`, a deep, older American storyteller.
  `--voice storyteller-9` is similar and a little slower.
  `--voice historian` is an intense, dramatic history podcaster. Any other of
  [Gemini's voices][gemini-voices], such as `Charon`, works too.
- Phonon's default is `Old Mortlake`, an old, low, slow British storyteller.
  `--fallback-voice Preston` picks a younger American one when Phonon takes over.
  Phonon's `historian` is `Trevor`, its closest voice to Gemini's, and it takes over
  from that one by itself.
- `--engine` picks `gemini`, the cheaper `gemini-lite`, `phonon`, or `kokoro`
  after `pip install -e '.[kokoro]'`. [Phonon's voices][voices] have samples to
  listen to.
- The pace and pauses are set to stay clear at 1.5 times speed in your audiobook
  app. The files themselves play at normal speed.
- Phonon and Kokoro are set up for English only.

[docs/voice-engines.md](docs/voice-engines.md) compares these engines with others
such as ElevenLabs, with prices and measurements.

[gemini-voices]: https://ai.google.dev/gemini-api/docs/speech-generation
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
