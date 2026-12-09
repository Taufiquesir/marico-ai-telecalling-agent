"""Test doubles for TTS (used by automated tests only)."""
from __future__ import annotations

from voice.tts.base import TextToSpeech, TTSError, TTSResult


class MockTTS(TextToSpeech):
    name = "mock"

    def __init__(self, fail: TTSError | None = None) -> None:
        self.fail, self.calls = fail, []

    def synthesize(self, text: str, language: str) -> TTSResult:
        self.calls.append((text, language))
        if self.fail:
            raise self.fail
        return TTSResult(b"ID3-fake-audio:" + text.encode()[:20], "audio/mpeg", self.name)
