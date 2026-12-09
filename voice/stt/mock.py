"""Test doubles for STT (used by automated tests only)."""
from __future__ import annotations

from voice.stt.base import SpeechToText, STTError, STTResult


class MockSTT(SpeechToText):
    """Returns scripted results (STTResult or STTError) in order; records the audio it was given."""

    name = "mock"

    def __init__(self, *results: STTResult | STTError, supports_confidence: bool = True) -> None:
        self.results = list(results)
        self.supports_confidence = supports_confidence
        self.calls: list[tuple[int, str, str]] = []

    def transcribe(self, audio: bytes, mime: str, language: str) -> STTResult:
        self.calls.append((len(audio), mime, language))
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
