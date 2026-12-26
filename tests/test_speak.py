import json
import wave

import pytest

from aoidos import speak, voices
from aoidos.speak import (
    PARAGRAPH_PAUSE, SCENE_PAUSE, SENTENCE_PAUSE, Piece, SpeakError, find_chapters, main,
    speak_text, split_text,
)


class FakeEngine:
    """Returns one second of sound per request and remembers the requests."""

    sample_rate = 100
    default_voice = "fake"
    fail_on = None

    def __init__(self):
        self.requests = []
        FakeEngine.last = self

    def speak(self, text, voice):
        if self.fail_on and self.fail_on in text:
            raise voices.VoiceError("broken")
        self.requests.append((text, voice))
        return [0.5] * 100


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setitem(speak.ENGINES, "phonon", FakeEngine)


@pytest.fixture
def book(tmp_path):
    names = ["001-one.txt", "002-two.txt"]
    for name in names:
        (tmp_path / name).write_text(f"Text of {name[:3]}.\n", encoding="utf-8")
    chapters = [{"title": name, "file": name} for name in names]
    (tmp_path / "book.json").write_text(json.dumps({"chapters": chapters}), encoding="utf-8")
    return tmp_path


def test_paragraphs_and_scenes_get_their_own_pauses():
    assert split_text("One.\nStill one.\n\nTwo.\n\n\nThree.\n") == [
        Piece("One. Still one.", PARAGRAPH_PAUSE),
        Piece("Two.", SCENE_PAUSE),
        Piece("Three.", PARAGRAPH_PAUSE),
    ]


def test_ornament_becomes_a_scene_break():
    assert split_text("* * *\n\nOne.\n\n* * *\n\nTwo.") == [
        Piece("One.", SCENE_PAUSE), Piece("Two.", PARAGRAPH_PAUSE),
    ]


def test_long_paragraph_is_cut_between_sentences():
    pieces = split_text("“Is it far?” she asked. It was not. Then she left.", limit=40)
    assert pieces == [
        Piece("“Is it far?” she asked. It was not.", SENTENCE_PAUSE),
        Piece("Then she left.", PARAGRAPH_PAUSE),
    ]


def test_long_sentence_is_cut_between_clauses_then_words():
    assert [p.text for p in split_text("one two three, four five six seven", limit=20)] == [
        "one two three,", "four five six seven",
    ]
    assert [p.text for p in split_text("one two three four", limit=9)] == [
        "one two", "three", "four",
    ]


@pytest.mark.parametrize("written, read", [
    ("CHAPTER XIV. The End", "Chapter 14. The End"),
    ("PART IX", "Part 9"),
    ("Act I’d rather skip", "Act I’d rather skip"),
    ("labelled “ORANGE MARMALADE”, but", "labelled “orange marmalade”, but"),
    ("the words “DRINK ME,” printed", "the words “drink me,” printed"),
    ("I saw NASA and the BBC. I, too", "I saw NASA and the BBC. I, too"),
])
def test_headings_and_capitals_are_made_readable(written, read):
    assert split_text(written)[0].text == read


@pytest.mark.parametrize("limit", [5, 40, 400])
def test_no_text_is_lost_and_no_piece_is_too_long(limit):
    text = ("“Oh dear! Oh dear!” she said—and ran; far, far away... " * 30) + "x" * 900
    pieces = [piece.text for piece in split_text(text, limit)]
    assert max(map(len, pieces)) <= limit
    letters = "".join(filter(str.isalnum, text))
    assert "".join(filter(str.isalnum, "".join(pieces))) == letters


def test_audio_holds_every_piece_and_pause(tmp_path):
    output = tmp_path / "out.wav"
    seconds = speak_text("One.\n\nTwo.", FakeEngine(), "v", output)
    assert seconds == pytest.approx(2 + 2 * PARAGRAPH_PAUSE)
    with wave.open(str(output)) as file:
        assert (file.getnchannels(), file.getsampwidth(), file.getframerate()) == (1, 2, 100)
        assert file.getnframes() == round(seconds * 100)


def test_samples_out_of_range_are_clipped():
    assert speak._pcm([2.0, -2.0, 0.0]) == b"\xff\x7f\x01\x80\x00\x00"


def test_failure_leaves_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(FakeEngine, "fail_on", "Two")
    with pytest.raises(voices.VoiceError):
        speak_text("One.\n\nTwo.", FakeEngine(), "v", tmp_path / "out.wav")
    assert list(tmp_path.iterdir()) == []


def test_empty_chapter_is_an_error(tmp_path):
    with pytest.raises(SpeakError, match="nothing to read"):
        speak_text(" \n* * *\n", FakeEngine(), "v", tmp_path / "out.wav")


def test_find_chapters(book):
    assert [p.name for p in find_chapters(book)] == ["001-one.txt", "002-two.txt"]
    assert [p.name for p in find_chapters(book, [2])] == ["002-two.txt"]
    with pytest.raises(SpeakError, match="no chapter 3"):
        find_chapters(book, [3])


def test_main_reads_the_book_and_keeps_finished_chapters(book, fake):
    (book / "001-one.wav").write_bytes(b"done")
    assert main([str(book)]) == 0
    assert (book / "001-one.wav").read_bytes() == b"done"
    assert (book / "002-two.wav").exists()
    assert FakeEngine.last.requests == [("Text of 002.", "fake")]


def test_main_writes_elsewhere_with_a_chosen_voice(book, fake, tmp_path):
    out = tmp_path / "audio"
    assert main([str(book / "001-one.txt"), "-o", str(out), "--voice", "Hugh"]) == 0
    assert (out / "001-one.wav").exists()
    assert FakeEngine.last.requests == [("Text of 001.", "Hugh")]


def test_main_reports_errors(tmp_path, fake, capsys):
    assert main([str(tmp_path)]) == 1
    assert "cannot read" in capsys.readouterr().err


def test_download_with_wrong_content_is_rejected(tmp_path):
    source, target = tmp_path / "model.bin", tmp_path / "cache" / "model.bin"
    source.write_bytes(b"model")
    with pytest.raises(voices.VoiceError, match="not the expected file"):
        voices.fetch(source.as_uri(), target, "0" * 64)
    assert list(target.parent.iterdir()) == []
    good = "9372c470eeadd5ecd9c3c74c2b3cb633f8e2f2fad799250a0f70d652b6b825e4"
    assert voices.fetch(source.as_uri(), target, good).read_bytes() == b"model"
