import base64
import io
import json
import urllib.error
import wave

import pytest

from aoidos import download, speak, voices
from aoidos.errors import Unavailable, VoiceError
from aoidos.listen import compare
from aoidos.speak import (
    PARAGRAPH_PAUSE, SCENE_PAUSE, SENTENCE_PAUSE, Piece, SpeakError, find_chapters, main,
    merge_paragraphs, speak_text, split_text,
)


class FakeEngine:
    """Returns one second of sound per request and remembers the requests."""

    sample_rate = 100
    default_voice = "fake"
    max_chars = 400
    reads_paragraphs = False
    fail_on = None

    def __init__(self):
        self.requests = []
        FakeEngine.last = self

    def speak(self, text, voice):
        if self.fail_on and self.fail_on in text:
            raise VoiceError("broken")
        self.requests.append((text, voice))
        return [0.5] * 100


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setitem(speak.ENGINES, "gemini", FakeEngine)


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
    with pytest.raises(VoiceError):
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
    with pytest.raises(VoiceError, match="not the expected file"):
        download.fetch(source.as_uri(), target, "0" * 64)
    assert list(target.parent.iterdir()) == []
    good = "9372c470eeadd5ecd9c3c74c2b3cb633f8e2f2fad799250a0f70d652b6b825e4"
    assert download.fetch(source.as_uri(), target, good).read_bytes() == b"model"


def test_paragraphs_are_merged_within_a_scene():
    pieces = split_text("One.\n\nTwo.\n\n\nThree.\n\nFour.\n\nFive.")
    assert merge_paragraphs(pieces, limit=12) == [
        Piece("One.\nTwo.", SCENE_PAUSE),
        Piece("Three.\nFour.", PARAGRAPH_PAUSE),
        Piece("Five.", PARAGRAPH_PAUSE),
    ]


def gemini_reply(samples=b"\x00\x40\x00\xc0", status="completed"):
    wav = io.BytesIO()
    with wave.open(wav, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(24000)
        file.writeframes(samples)
    audio = {"type": "audio", "data": base64.b64encode(wav.getvalue()).decode()}
    return {"status": status, "steps": [{"type": "model_output", "content": [audio]}]}


class FakeListener:
    """Hears what the test tells it to, then the right text."""

    heard = []

    def find_flaw(self, text, samples, rate):
        return compare(text, self.heard.pop(0) if self.heard else text)


@pytest.fixture
def google(monkeypatch):
    """Answers Gemini requests from a list, and records the requests."""
    answers, requests = [], []

    def urlopen(request, timeout):
        requests.append(request)
        answer = answers.pop(0)
        if isinstance(answer, tuple):
            code, message = answer
            body = io.BytesIO(json.dumps({"error": {"message": message}}).encode())
            raise urllib.error.HTTPError(request.full_url, code, "reason", {}, body)
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setenv("GEMINI_API_KEY", "key")
    monkeypatch.setattr(voices.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(voices.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(voices, "Listener", FakeListener)
    monkeypatch.setattr(FakeListener, "heard", [])
    return answers, requests


def test_gemini_keeps_instructions_out_of_the_text(google):
    answers, requests = google
    answers.append(gemini_reply())
    assert voices.Gemini().speak("Hello.", "Kore") == [0.5, -0.5]
    body = json.loads(requests[0].data)
    assert body["input"][0]["content"][0]["text"] == "Hello."
    assert body["generation_config"] == {"speech_config": [{"voice": "Kore"}]}
    assert requests[0].get_header("X-goog-api-key") == "key"


@pytest.mark.parametrize("voice, sent, style", [
    ("storyteller-12", "en-us-storyteller-12", voices.Gemini.STORYTELLER),
    ("Storyteller-9", "en-us-storyteller-9", voices.Gemini.STORYTELLER),
    ("historian", "en-us-podcaster-5", voices.Gemini.HISTORIAN),
    ("Charon", "Charon", voices.Gemini.STYLE),
])
def test_gemini_voices_have_their_own_style(google, voice, sent, style):
    answers, requests = google
    answers.append(gemini_reply())
    voices.Gemini().speak("Hello.", voice)
    body = json.loads(requests[0].data)
    assert body["generation_config"]["speech_config"] == [{"voice": sent}]
    assert body["input"][0]["content"][0]["annotations"][0]["style"] == style


def test_gemini_tries_again_when_busy(google):
    answers, requests = google
    answers += [(429, "slow down"), (503, "busy"), gemini_reply()]
    assert len(voices.Gemini().speak("Hello.", "Kore")) == 2
    assert len(requests) == 3


@pytest.mark.parametrize("answers, unavailable, message", [
    ([(400, "no such voice")], False, "no such voice"),
    ([(402, "credits depleted")], True, "out of credits"),
    ([(429, "Quota exceeded: requests per day")], False, "after midnight"),
    ([(429, "spend limit")] * 4, True, "spend limit"),
    ([(503, "busy")] * 4, False, "busy"),
    ([gemini_reply(status="incomplete")], False, "did not finish"),
])
def test_gemini_failures(google, answers, unavailable, message):
    google[0].extend(answers)
    with pytest.raises(VoiceError, match=message) as caught:
        voices.Gemini().speak("Hello.", "Kore")
    assert isinstance(caught.value, Unavailable) == unavailable
    assert google[0] == []


TEXT = "In another moment down went Alice after it, never once considering how to get out."


def test_gemini_reads_again_when_it_skipped_something(google):
    google[0].extend([gemini_reply(b"\0\0"), gemini_reply()])
    FakeListener.heard = ["In another moment"]
    assert voices.Gemini().speak(TEXT, "Kore") == [0.5, -0.5]


def test_gemini_keeps_the_best_reading_and_warns(google, capsys):
    google[0].extend([gemini_reply(b"\0\0"), gemini_reply(), gemini_reply(b"\0\0")])
    FakeListener.heard = ["In", "In another moment down", "In another"]
    assert voices.Gemini().speak(TEXT, "Kore") == [0.5, -0.5]
    assert "may have skipped 11 words" in capsys.readouterr().err


def test_compare_finds_skipped_and_added_passages():
    assert compare(TEXT, "in another moment, down went ALICE after it never once "
                         "considering how too get out") is None
    assert compare(TEXT, "In another moment").kind == "skipped"
    assert compare(TEXT, f"{TEXT} {TEXT}").kind == "added"


def test_fallback_takes_over_from_the_start_of_the_chapter(book, monkeypatch, capsys):
    class RunsOut(FakeEngine):
        def speak(self, text, voice):
            if "002" in text and "More" in text:
                raise Unavailable("out of credits")
            return super().speak(text, voice)

    class Local(FakeEngine):
        default_voice = "local"

    (book / "002-two.txt").write_text("Text of 002.\n\n\nMore of 002.", encoding="utf-8")
    monkeypatch.setitem(speak.ENGINES, "gemini", RunsOut)
    monkeypatch.setitem(speak.ENGINES, "phonon", Local)
    assert main([str(book), "--voice", "Charon"]) == 0
    assert FakeEngine.last.requests == [("Text of 002.", "local"), ("More of 002.", "local")]
    output = capsys.readouterr()
    assert "by gemini, Charon" in output.out and "by phonon, local" in output.out
    assert "phonon reads from 002-two.txt on" in output.err


def test_no_key_uses_the_fallback_unless_it_is_off(book, monkeypatch, capsys):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setitem(speak.ENGINES, "phonon", FakeEngine)
    assert main([str(book), "--chapter", "1", "--fallback", "none"]) == 1
    assert "GEMINI_API_KEY is not set" in capsys.readouterr().err
    assert main([str(book), "--chapter", "1", "--fallback-voice", "Hugh"]) == 0
    assert "by phonon, Hugh" in capsys.readouterr().out


@pytest.mark.parametrize("voice, fallback", [("Historian", "Trevor"), ("Charon", "Local voice")])
def test_fallback_has_the_same_kind_of_voice(book, monkeypatch, capsys, voice, fallback):
    class Local(FakeEngine):
        default_voice = "Local voice"
        CAST = voices.Phonon.CAST

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setitem(speak.ENGINES, "phonon", Local)
    assert main([str(book), "--chapter", "1", "--voice", voice]) == 0
    assert f"by phonon, {fallback}" in capsys.readouterr().out


def test_passages_full_of_dates_are_shorter():
    text = "He ruled (1361, 1363,1365), and " * 10 + "then he died."
    pieces = split_text(text, 400)
    assert all(len(piece.text) <= 200 for piece in pieces)
    assert " ".join(piece.text for piece in pieces) == text.replace("1363,1365", "1363, 1365")
    assert split_text("It cost 1,234,567 coins.", 400)[0].text == "It cost 1,234,567 coins."
