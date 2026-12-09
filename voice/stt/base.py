"""Speech-to-text abstraction."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class STTError(Exception):
    """kind: config | timeout | connection | provider | bad_audio | unsupported_language | client_side."""

    def __init__(self, kind: str, message: str = "", retryable: bool = False) -> None:
        super().__init__(message or kind)
        self.kind, self.retryable = kind, retryable


@dataclass(frozen=True)
class STTResult:
    text: str
    confidence: float | None      # None = this provider does not report confidence (never invented)
    language: str | None
    provider: str


class SpeechToText(ABC):
    name: str = "base"
    supports_confidence: bool = False   # does transcribe() ever return a real confidence?
    server_side: bool = True            # False: recognition happens in the browser and text is sent to us

    @abstractmethod
    def transcribe(self, audio: bytes, mime: str, language: str) -> STTResult:
        """Blocking call (run it in a worker thread). ``language`` is the agent's language code (hi/en/...)."""

    def describe(self) -> dict[str, object]:
        return {"provider": self.name, "server_side": self.server_side, "supports_confidence": self.supports_confidence}
