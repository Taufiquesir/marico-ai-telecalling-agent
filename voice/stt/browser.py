"""Browser-side recognition (Web Speech API). The server only receives text, never audio."""
from __future__ import annotations

from voice.stt.base import SpeechToText, STTError, STTResult


class BrowserSTT(SpeechToText):
    name = "browser"
    server_side = False
    supports_confidence = False     # the browser may attach a confidence per message; the server does not rely on it here

    def transcribe(self, audio: bytes, mime: str, language: str) -> STTResult:
        raise STTError("client_side", "Speech recognition runs in the browser for this provider; send text.")
