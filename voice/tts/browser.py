"""Browser-side speech (speechSynthesis). The server sends text only."""
from __future__ import annotations

from voice.tts.base import TextToSpeech, TTSError, TTSResult


class BrowserTTS(TextToSpeech):
    name = "browser"
    server_side = False

    def synthesize(self, text: str, language: str) -> TTSResult:
        raise TTSError("client_side", "Speech is produced in the browser for this provider.")
