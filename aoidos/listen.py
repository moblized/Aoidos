"""Check speech against its text by listening to it with speech recognition.

This finds passages that a voice engine skipped, repeated or made up. It can't
judge how a word was pronounced.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from .download import cache_dir, fetch
from .errors import VoiceError

MIN_WORDS = 8  # shorter differences are mostly the recogniser's own mistakes


@dataclass(frozen=True)
class Flaw:
    kind: str  # "skipped" or "added"
    words: int
    passage: str

    def __str__(self) -> str:
        return f'{self.kind} {self.words} words: "{self.passage}"'


class Listener:
    """Whisper base.en, which runs on this computer. The model is MIT licensed."""

    MODEL = (
        "https://huggingface.co/Systran/faster-whisper-base.en/resolve/"
        "3d3d5dee26484f91867d81cb899cfcf72b96be6c/"
    )
    FILES = {
        "config.json": "f3bc3821e9fc76a27bae538e11ae5b677dcdd352b4600429ce7951d398569aeb",
        "tokenizer.json": "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df",
        "vocabulary.txt": "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf",
        "model.bin": "2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef",
    }
    RATE = 16000

    def __init__(self) -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as error:
            raise VoiceError(
                "the check of Gemini's readings is not installed: pip install 'aoidos[gemini]'"
            ) from error
        folder = cache_dir() / "faster-whisper-base.en"
        for name, sha in self.FILES.items():
            fetch(self.MODEL + name, folder / name, sha)
        self._model = WhisperModel(str(folder), device="cpu", compute_type="int8")

    def find_flaw(self, text: str, samples, rate: int) -> Flaw | None:
        return compare(text, self._transcribe(samples, rate))

    def _transcribe(self, samples, rate: int) -> str:
        import numpy as np

        times = np.arange(0, len(samples), rate / self.RATE)
        audio = np.interp(times, np.arange(len(samples)), samples).astype(np.float32)
        segments, _ = self._model.transcribe(
            audio, beam_size=1, condition_on_previous_text=False
        )
        return " ".join(segment.text for segment in segments)


def compare(text: str, heard: str) -> Flaw | None:
    """Return the longest passage that is only in ``text`` or only in ``heard``."""
    wanted, got = _words(text), _words(heard)
    flaws = []
    matcher = difflib.SequenceMatcher(None, wanted, got, autojunk=False)
    for _, a, b, c, d in matcher.get_opcodes():
        surplus = (b - a) - (d - c)
        if surplus >= MIN_WORDS:
            flaws.append(Flaw("skipped", surplus, _excerpt(wanted[a:b])))
        elif -surplus >= MIN_WORDS:
            flaws.append(Flaw("added", -surplus, _excerpt(got[c:d])))
    return max(flaws, key=lambda flaw: flaw.words, default=None)


def _words(text: str) -> list[str]:
    text = re.sub(r"['’]", "", text.lower())
    return re.findall(r"[^\W_]+", text)


def _excerpt(words: list[str]) -> str:
    return " ".join(words[:12]) + (" ..." if len(words) > 12 else "")
