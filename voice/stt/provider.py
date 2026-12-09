"""Select the STT provider from configuration. Implementations live in their own modules."""
from __future__ import annotations

from voice import config
from voice.stt.base import SpeechToText, STTError


class DisabledSTT(SpeechToText):
    name = "none"
    server_side = False

    def transcribe(self, audio, mime, language):  # noqa: ANN001
        raise STTError("config", "Speech recognition is disabled; use text input.")


def get_stt_provider(name: str | None = None) -> SpeechToText:
    name = (name or config.STT_PROVIDER or "browser").strip().lower()
    if name == "browser":
        from voice.stt.browser import BrowserSTT
        return BrowserSTT()
    if name == "deepgram":
        from voice.stt.deepgram import DeepgramSTT
        return DeepgramSTT()
    if name == "whisper":
        from voice.stt.whisper import WhisperSTT
        return WhisperSTT()
    if name == "none":
        return DisabledSTT()
    raise ValueError(f"Unknown STT provider '{name}' (use browser, deepgram, whisper or none)")
