"""Text-to-speech abstraction."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class TTSError(Exception):
    """kind: config | timeout | connection | provider | unsupported_language | client_side."""

    def __init__(self, kind: str, message: str = "", retryable: bool = False) -> None:
        super().__init__(message or kind)
        self.kind, self.retryable = kind, retryable


@dataclass(frozen=True)
class TTSResult:
    audio: bytes
    mime: str
    provider: str


class TextToSpeech(ABC):
    name: str = "base"
    server_side: bool = True   # False: the browser speaks the text itself (speechSynthesis)

    @abstractmethod
    def synthesize(self, text: str, language: str) -> TTSResult:
        """Blocking call (run in a worker thread)."""

    def describe(self) -> dict[str, object]:
        return {"provider": self.name, "server_side": self.server_side}
