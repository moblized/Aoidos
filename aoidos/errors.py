"""Errors that the voice engines and their helpers raise."""


class VoiceError(Exception):
    """A problem with a voice engine that the caller can fix."""


class Unavailable(VoiceError):
    """An engine can't be used now, such as when its credits have run out."""


class VoiceRefused(VoiceError):
    """A voice server answered, but would not do what was asked."""
