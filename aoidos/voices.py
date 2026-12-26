"""Voice engines that run on this computer, without an API key.

Each engine has a ``sample_rate``, a default voice in ``default_voice`` and a
``speak(text, voice)`` method that returns mono float samples between -1 and 1.
To add an engine, write a class like these and list it in ``ENGINES``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import urllib.request
from pathlib import Path


class VoiceError(Exception):
    """A problem with a voice engine that the caller can fix."""


class Phonon:
    """Gradium's Phonon 31M, English only. The model and voices are Apache 2.0."""

    default_voice = "Bryony"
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
        self._tts = ptts.TTS(str(self._folder), lang="en", quant="f32")
        self._voices: set[str] = set()
        self.sample_rate = self._tts.sample_rate

    def speak(self, text: str, voice: str):
        if voice not in self._voices:
            self._tts.add_voice(voice, str(self._find_voice(voice)))
            self._voices.add(voice)
        return self._tts.synth(text, voice=voice)

    def _find_voice(self, voice: str) -> Path:
        catalog = fetch(self.VOICES + "voices.jsonl", self._folder / "voices.jsonl")
        for line in catalog.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            if entry["name"] == voice and entry["language"] == "en":
                name = entry["filename"].rsplit("/", 1)[1]
                return fetch(self.VOICES + entry["filename"], self._folder / "voices" / name)
        raise VoiceError(f"Phonon has no English voice {voice!r}")


class Kokoro:
    """Kokoro 82M. The model and voices are Apache 2.0.

    It relies on espeak-ng for pronunciation, which is GPL 3.0. That matters
    only to someone who distributes a program with it built in.
    """

    default_voice = "af_heart"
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


ENGINES = {"phonon": Phonon, "kokoro": Kokoro}


def cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "aoidos"


def fetch(url: str, target: Path, sha256: str | None = None) -> Path:
    """Download ``url`` to ``target`` once, check it, and return ``target``."""
    if target.exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f"{target.name}.{os.getpid()}.part")
    try:
        with urllib.request.urlopen(url) as response, partial.open("wb") as file:
            shutil.copyfileobj(response, file)
        with partial.open("rb") as file:
            digest = hashlib.sha256()
            while block := file.read(1 << 20):
                digest.update(block)
        if sha256 and digest.hexdigest() != sha256:
            raise VoiceError(f"{url} is not the expected file")
        os.replace(partial, target)
    except OSError as error:
        raise VoiceError(f"cannot download {url}: {error}") from error
    finally:
        partial.unlink(missing_ok=True)
    return target
