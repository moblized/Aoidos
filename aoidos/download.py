"""Download model files once and keep them."""

from __future__ import annotations

import hashlib
import os
import shutil
import urllib.request
from pathlib import Path

from .errors import VoiceError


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
