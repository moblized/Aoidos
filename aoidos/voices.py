"""Voice engines: Phonon and Kokoro run on this computer, Gemini is a paid service.

``Remote`` uses a voice server on another computer, such as one with a graphics card.

Each engine has a ``sample_rate``, a default voice in ``default_voice``, the most
text to send at once in ``max_chars`` and a ``speak(text, voice)`` method that
returns mono float samples between -1 and 1. ``sample_rate`` may be unknown until
the first ``speak``. An engine with ``reads_paragraphs``
gets several paragraphs at once, one per line, and pauses between them by itself.
To add an engine, write a class like these and list it in ``ENGINES``.
"""

from __future__ import annotations

import array
import base64
import functools
import http.client
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from urllib.parse import quote

from .download import cache_dir, fetch
from .errors import Unavailable, VoiceError, VoiceRefused
from .listen import Listener
from .years import say_years

OUT_OF_MEMORY = re.compile(r"out of memory|\boom\b", re.I)
READINGS = 3  # times to ask for a passage before accepting a flawed reading


def best_reading(text: str, readings, rate, listener: Listener, name: str):
    """Return the first of ``readings`` without a flaw, or else the least flawed one.

    ``readings`` is lazy, so that a later one is only made when it is needed.
    ``rate`` is a function, because the sample rate may come with the first reading.
    """
    flawed = []
    for samples in readings:
        flaw = listener.find_flaw(text, samples, rate())
        if flaw is None:
            return samples
        flawed.append((flaw, samples))
    flaw, samples = min(flawed, key=lambda reading: reading[0].words)
    print(f"warning: {name} may have {flaw}", file=sys.stderr)
    return samples


class Phonon:
    """Gradium's Phonon 31M, English only. The model and voices are Apache 2.0."""

    default_voice = "Old Mortlake"  # an old, low, slow storyteller
    # Gemini voices of ours with a counterpart here: the closest in pitch and liveliness.
    CAST = {"historian": "Trevor"}
    max_chars = 400  # it reads this much without losing words
    reads_paragraphs = False
    # Slower than the model's own pace, which was misheard more often at 1.5x.
    SLOWDOWN = 0.6
    # Pinned, so that a book keeps the same voice when the model is updated.
    MODEL = (
        "https://huggingface.co/gradium/phonon-31m-en/resolve/"
        "a924866d9e6e2ad91fc3c797d3ef28587f021026/"
    )
    FILES = {
        "config.json": "b5d0f88353638370d94035b7d73d7d6577c0554d78f8d7ecfd40490aae39ae85",
        "tokenizer.json": "691a00068fa7b989f2f3e5ae5daa2d1a5bb319f2d5360deafcfb19a8bb6e7936",
        "model.safetensors": "8a04cf833cfe69b67c2ec968b2d31244655b9accc84ade9c0ebcc176f2074607",
    }
    VOICES = (
        "https://huggingface.co/gradium/phonon-voices/resolve/"
        "6eb682034a8b7ddf8b0cc14664975b93f1bcb403/"
    )

    def __init__(self) -> None:
        try:
            import ptts
        except ImportError as error:
            raise VoiceError("Phonon is not installed: pip install 'aoidos[phonon]'") from error
        self._folder = cache_dir() / "phonon-31m-en"
        for name, sha in self.FILES.items():
            fetch(self.MODEL + name, self._folder / name, sha)
        # Full precision. The smaller 8-bit model was misheard more often.
        self._tts = ptts.TTS(str(self._folder), lang="en", quant="f32",
                             conditions={"duration_delta": self.SLOWDOWN})
        self._voices: set[str] = set()
        self.sample_rate = self._tts.sample_rate

    def speak(self, text: str, voice: str):
        voice = self.CAST.get(voice.lower(), voice)
        if voice not in self._voices:
            self._tts.add_voice(voice, str(self._find_voice(voice)))
            self._voices.add(voice)
        # It says 1206 as "one thousand two hundred six" if left to itself.
        return self._tts.synth(say_years(text), voice=voice)

    @classmethod
    def catalog(cls) -> list[dict]:
        """List the English voices, each with a name and a description."""
        path = fetch(cls.VOICES + "voices.jsonl", cache_dir() / "phonon-31m-en" / "voices.jsonl")
        entries = map(json.loads, path.read_text(encoding="utf-8").splitlines())
        return [entry for entry in entries if entry["language"] == "en"]

    def _find_voice(self, voice: str) -> Path:
        for entry in self.catalog():
            if entry["name"].lower() == voice.lower():
                name = entry["filename"].rsplit("/", 1)[1]
                return fetch(self.VOICES + entry["filename"], self._folder / "voices" / name)
        raise VoiceError(f"Phonon has no English voice {voice!r}")


class Kokoro:
    """Kokoro 82M. The model and voices are Apache 2.0.

    It relies on espeak-ng for pronunciation, which is GPL 3.0. That matters
    only to someone who distributes a program with it built in.
    """

    default_voice = "af_heart"
    max_chars = 400
    reads_paragraphs = False
    SOURCE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
    FILES = {
        "kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
        "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
    }

    def __init__(self) -> None:
        try:
            import kokoro_onnx
        except ImportError as error:
            raise VoiceError("Kokoro is not installed: pip install 'aoidos[kokoro]'") from error
        model, voices = (
            fetch(self.SOURCE + name, cache_dir() / name, sha) for name, sha in self.FILES.items()
        )
        self._tts = kokoro_onnx.Kokoro(str(model), str(voices))
        self.sample_rate = kokoro_onnx.SAMPLE_RATE

    def speak(self, text: str, voice: str):
        if voice not in self._tts.get_voices():
            raise VoiceError(f"Kokoro has no voice {voice!r}")
        # The first letter of a voice's name is its accent: a for US, b for British.
        accent = "en-gb" if voice.startswith("b") else "en-us"
        return self._tts.create(text, voice=voice, lang=accent)[0]


class Gemini:
    """Google's Gemini 3.8 Flash TTS. Google charges the key's account.

    The key comes from the ``GEMINI_API_KEY`` environment variable. Gemini
    sometimes skips or repeats a passage, so every reply is checked against the
    text and requested again if it doesn't match.
    """

    default_voice = "storyteller-12"
    # Long requests keep the delivery even and use up fewer of the requests that
    # Google allows per day. This is about 3 of the 11 minutes a reply can hold.
    max_chars = 3000
    reads_paragraphs = True
    sample_rate = 24000
    model = "gemini-3.8-flash-tts"
    STYLE = "Audiobook narration with clear articulation and a steady, unhurried pace"
    STORYTELLER = (
        "An older American storyteller reading an audiobook: deep, weathered voice, "
        "unhurried and quietly dramatic, with clear articulation"
    )
    HISTORIAN = (
        "A passionate history storyteller on a long-form podcast: intense, conversational "
        "and dramatic, building tension, punching key words, with sudden pauses and clear "
        "articulation"
    )
    # Voices with their own name or style here: name to use, Google's name, style.
    # Any other voice is sent to Google as it is, with STYLE.
    CAST = {
        "storyteller-12": ("en-us-storyteller-12", STORYTELLER),
        "storyteller-9": ("en-us-storyteller-9", STORYTELLER),
        "historian": ("en-us-podcaster-5", HISTORIAN),
    }
    URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
    WAITS = (5, 20, 60)  # seconds before each new try when the service is busy

    def __init__(self) -> None:
        self._key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not self._key:
            raise Unavailable("GEMINI_API_KEY is not set")
        self._listener = Listener()

    def speak(self, text: str, voice: str):
        readings = (self._read(text, voice) for _ in range(READINGS))
        return best_reading(text, readings, lambda: self.sample_rate, self._listener, "Gemini")

    def _read(self, text: str, voice: str) -> list[float]:
        # Instructions go in "style". Gemini reads them aloud if they are in the text.
        voice, direction = self.CAST.get(voice.lower(), (voice, self.STYLE))
        style = {"type": "speech_metadata", "style": direction}
        reply = self._post({
            "model": self.model,
            "input": [{"type": "user_input", "content": [
                {"type": "text", "text": text, "annotations": [style]},
            ]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": voice}]},
            "store": False,
        })
        audio = [content["data"] for step in reply.get("steps", [])
                 for content in step.get("content", []) if content.get("type") == "audio"]
        if reply.get("status") != "completed" or not audio:
            raise VoiceError(f"Gemini did not finish ({reply.get('status')}): {text[:60]}...")
        samples = array.array("h")
        for data in audio:
            with wave.open(io.BytesIO(base64.b64decode(data))) as file:
                layout = (file.getnchannels(), file.getsampwidth(), file.getframerate())
                if layout != (1, 2, self.sample_rate):
                    raise VoiceError(f"Gemini sent audio in an unexpected format: {layout}")
                samples.frombytes(file.readframes(file.getnframes()))
        if sys.byteorder == "big":
            samples.byteswap()
        return [sample / 32768 for sample in samples]

    def _post(self, body: dict) -> dict:
        request = urllib.request.Request(
            self.URL, json.dumps(body).encode(),
            {"Content-Type": "application/json", "x-goog-api-key": self._key},
        )
        for wait in (*self.WAITS, None):
            failure = VoiceError
            try:
                with urllib.request.urlopen(request, timeout=300) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                details = error.read().decode("utf-8", "replace")
                problem = f"error {error.code}: {_google_message(details) or error.reason}"
                if error.code == 402:
                    raise Unavailable(f"Gemini is out of credits, {problem}") from error
                if error.code == 429 and re.search(r"per ?day", details, re.I):
                    raise VoiceError(
                        "Gemini's daily limit is used up. Run the same command after midnight "
                        "Pacific time to carry on: finished chapters are kept"
                    ) from error
                if error.code == 429:
                    failure = Unavailable  # also how Google reports a spending limit
                elif error.code < 500:
                    raise VoiceError(f"Gemini request failed, {problem}") from error
            except (OSError, ValueError) as error:
                problem = str(error)
            if wait is not None:
                time.sleep(wait)
        raise failure(f"Gemini request failed, {problem}")


def _google_message(details: str) -> str | None:
    try:
        return json.loads(details)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return None


class Remote:
    """A voice server on another computer that speaks OpenAI's speech API.

    The settings come from the arguments, or else from ``AOIDOS_VOICE_URL``,
    ``AOIDOS_VOICE_MODEL`` and ``AOIDOS_VOICE_KEY``. ``extra`` holds more fields for
    each request, such as a style that only this server understands.
    """

    default_voice = "storyteller"
    reads_paragraphs = False
    TIMEOUT = 600  # a long passage can take minutes, and the first one loads the model

    def __init__(self, url: str = "", model: str = "", key: str = "", max_chars: int = 600,
                 extra: dict | None = None) -> None:
        self._url = (url or os.environ.get("AOIDOS_VOICE_URL", "")).rstrip("/")
        self._model = model or os.environ.get("AOIDOS_VOICE_MODEL", "")
        self._key = key or os.environ.get("AOIDOS_VOICE_KEY", "")
        self._extra = extra or {}
        self.max_chars = max_chars
        self.sample_rate = None
        if not self._url:
            raise Unavailable("AOIDOS_VOICE_URL is not set")

    @functools.cached_property
    def _listener(self) -> Listener:
        return Listener()

    def speak(self, text: str, voice: str):
        # The same seed gives the same reading, so each new try needs its own.
        readings = (self._read(text, voice, seed) for seed in range(1, READINGS + 1))
        return best_reading(text, readings, lambda: self.sample_rate, self._listener,
                            "The voice server")

    def voices(self) -> list[str]:
        """List the server's voices. Not every server can, so the list may be empty."""
        try:
            reply = json.loads(self._send(f"/v1/audio/voices?model={quote(self._model)}",
                                          timeout=15))
        except (VoiceRefused, ValueError):
            return []
        entries = reply.get("voices", reply.get("data", [])) if isinstance(reply, dict) else reply
        names = [e.get("name") or e.get("id") if isinstance(e, dict) else e for e in entries]
        return [name for name in names if isinstance(name, str)]

    def _read(self, text: str, voice: str, seed: int):
        reply = self._send("/v1/audio/speech", {
            "model": self._model, "input": say_years(text), "voice": voice,
            "response_format": "wav", "seed": seed, **self._extra,
        })
        try:
            with wave.open(io.BytesIO(reply)) as file:
                layout = (file.getnchannels(), file.getsampwidth())
                rate = file.getframerate()
                samples = array.array("h")
                if layout == (1, 2):
                    samples.frombytes(file.readframes(file.getnframes()))
        except (wave.Error, EOFError) as error:
            raise VoiceError(f"the voice server did not send a 16-bit WAV: {error}") from error
        if layout != (1, 2) or rate != (self.sample_rate or rate):
            raise VoiceError(f"the voice server sent audio in an unexpected format: "
                             f"{layout[0]} channels, {8 * layout[1]} bits, {rate} Hz")
        self.sample_rate = rate
        if sys.byteorder == "big":
            samples.byteswap()
        return [sample / 32768 for sample in samples]

    def _send(self, path: str, body: dict | None = None, timeout: float = TIMEOUT) -> bytes:
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        data = None if body is None else json.dumps(body).encode()
        try:
            request = urllib.request.Request(self._url + path, data, headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            details = error.read().decode("utf-8", "replace").strip()[:300]
            problem = f"error {error.code}: {details or error.reason}"
            # A server that is starting or busy says so with one of these. Its graphics card
            # can also be full for a while, because another program is using it.
            busy = error.code in (429, 502, 503, 504) or OUT_OF_MEMORY.search(details)
            failure = Unavailable if busy else VoiceRefused
            raise failure(f"The voice server refused, {problem}") from error
        except (OSError, http.client.HTTPException) as error:
            raise Unavailable(f"The voice server can't be reached: {error}") from error
        except ValueError as error:
            raise VoiceError(f"{self._url} is not a valid address: {error}") from error


class Checked:
    """An engine whose every reading is compared with its text, as Gemini's are."""

    def __init__(self, engine) -> None:
        self._engine = engine
        self._listener = Listener()
        self.default_voice = engine.default_voice
        self.max_chars = engine.max_chars
        self.reads_paragraphs = engine.reads_paragraphs
        self.sample_rate = engine.sample_rate

    def speak(self, text: str, voice: str):
        readings = (self._engine.speak(text, voice) for _ in range(READINGS))
        return best_reading(text, readings, lambda: self.sample_rate, self._listener,
                            type(self._engine).__name__)


class GeminiLite(Gemini):
    """Gemini 3.8 Flash-Lite TTS, which costs less and scores slightly lower."""

    model = "gemini-3.8-flash-lite-tts"


ENGINES = {"gemini": Gemini, "gemini-lite": GeminiLite, "phonon": Phonon, "kokoro": Kokoro,
           "remote": Remote}
