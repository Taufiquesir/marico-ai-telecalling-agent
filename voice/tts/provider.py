"""Select the TTS provider from configuration."""
from __future__ import annotations

from voice import config
from voice.tts.base import TextToSpeech, TTSError


class DisabledTTS(TextToSpeech):
    name = "none"
    server_side = False

    def synthesize(self, text, language):  # noqa: ANN001
        raise TTSError("config", "Text-to-speech is disabled.")


def get_tts_provider(name: str | None = None) -> TextToSpeech:
    name = (name or config.TTS_PROVIDER or "browser").strip().lower()
    if name == "browser":
        from voice.tts.browser import BrowserTTS
        return BrowserTTS()
    if name == "openai":
        from voice.tts.openai_tts import OpenAITTS
        return OpenAITTS()
    if name == "none":
        return DisabledTTS()
    raise ValueError(f"Unknown TTS provider '{name}' (use browser, openai or none)")
