"""The voice server client, against a small server that speaks OpenAI's speech API."""

import io
import json
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aoidos import voices
from aoidos.errors import Unavailable, VoiceError
from aoidos.listen import compare
from aoidos.speak import speak_text
from aoidos.voices import Checked, Remote

LONG = "one two three four five six seven eight nine ten eleven twelve"


def wav(rate=44100, channels=1, width=2):
    file = io.BytesIO()
    with wave.open(file, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(width)
        out.setframerate(rate)
        out.writeframes(bytes(rate * channels * width))
    return file.getvalue()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.answer(self.server.voices)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, body, self.headers["Authorization"]))
        self.answer(self.server.audio)

    def answer(self, body):
        self.send_response(self.server.status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class FakeListener:
    """Hears the texts in ``heard`` one after another, and then the right text."""

    heard = []

    def find_flaw(self, text, samples, rate):
        return compare(text, FakeListener.heard.pop(0)) if FakeListener.heard else None


@pytest.fixture(autouse=True)
def listener(monkeypatch):
    monkeypatch.setattr(voices, "Listener", FakeListener)
    monkeypatch.setattr(FakeListener, "heard", [])


@pytest.fixture
def server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.requests, server.status, server.audio, server.voices = [], 200, wav(), b"{}"
    server.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def test_request_and_sample_rate(server, tmp_path):
    engine = Remote(server.url + "/", "breeze", "secret", extra={"options": {"instruct": "calm"}})
    speak_text("In 1206 he rode.", engine, "historian", tmp_path / "a.wav")
    assert server.requests == [("/v1/audio/speech", {
        "model": "breeze", "input": "In twelve oh six he rode.", "voice": "historian",
        "response_format": "wav", "seed": 1, "options": {"instruct": "calm"},
    }, "Bearer secret")]
    with wave.open(str(tmp_path / "a.wav")) as file:
        assert file.getframerate() == 44100


def test_a_flawed_reading_is_asked_for_again_with_another_seed(server):
    FakeListener.heard = ["one two"]
    Remote(server.url).speak(LONG, "historian")
    assert [body["seed"] for _, body, _ in server.requests] == [1, 2]


def test_a_stream_header_without_a_length_is_read(server):
    audio = bytearray(wav(rate=8000))
    audio[4:8] = audio[40:44] = b"\xff\xff\xff\xff"
    server.audio = bytes(audio)
    assert len(Remote(server.url).speak("Hello.", "historian")) == 8000


@pytest.mark.parametrize("audio", [b"not audio", wav(channels=2), wav(width=1)])
def test_audio_it_cannot_use_is_explained(server, audio):
    server.audio = audio
    with pytest.raises(VoiceError, match="voice server"):
        Remote(server.url).speak("Hello.", "historian")


@pytest.mark.parametrize("status, waits", [(503, True), (429, True), (400, False), (500, False)])
def test_only_a_busy_server_is_worth_waiting_for(server, status, waits):
    server.status = status
    with pytest.raises(VoiceError) as error:
        Remote(server.url).speak("Hello.", "historian")
    assert isinstance(error.value, Unavailable) is waits


def test_a_full_graphics_card_is_worth_waiting_for(server):
    server.status = 500
    server.audio = b'{"error": {"message": "cudaMalloc failed: out of memory"}}'
    with pytest.raises(Unavailable, match="out of memory"):
        Remote(server.url).speak("Hello.", "historian")


def test_a_server_that_is_off_is_worth_waiting_for():
    with pytest.raises(Unavailable, match="can't be reached"):
        Remote("http://127.0.0.1:9").speak("Hello.", "historian")


@pytest.mark.parametrize("reply, names", [
    (b'{"voices": ["a", "b"]}', ["a", "b"]),
    (b'{"voices": [{"id": "a", "name": "A"}, {"id": "b"}]}', ["A", "b"]),
    (b"<html>", []),
])
def test_voices(server, reply, names):
    server.voices = reply
    assert Remote(server.url).voices() == names


def test_a_server_without_a_voice_list_is_accepted(server):
    server.status = 404
    assert Remote(server.url).voices() == []


def test_checked_keeps_the_least_flawed_reading(capsys):
    class Engine:
        default_voice, max_chars, reads_paragraphs, sample_rate = "a", 400, False, 100
        count = 0

        def speak(self, text, voice):
            self.count += 1
            return [self.count]

    FakeListener.heard = ["", "one two three", "one"]
    assert Checked(Engine()).speak(LONG, "a") == [2]
    assert "Engine may have skipped 9 words" in capsys.readouterr().err
