"""OpenAI text-to-speech (REST, mp3). NOT verified against the live service in this project."""
from __future__ import annotations

import json
import os

from voice import config
from voice.http import HttpFailure, HttpPost, post
from voice.languages import INITIAL_VOICE_SCOPE
from voice.tts.base import TextToSpeech, TTSError, TTSResult

URL = "https://api.openai.com/v1/audio/speech"


class OpenAITTS(TextToSpeech):
    name = "openai"

    def __init__(self, api_key: str | None = None, model: str | None = None, voice: str | None = None,
                 timeout: float | None = None, http: HttpPost = post) -> None:
        self._key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model or os.getenv("MARICO_OPENAI_TTS_MODEL", "tts-1")
        self.voice = voice or os.getenv("MARICO_OPENAI_TTS_VOICE", "alloy")
        self.timeout = timeout or config.PROVIDER_TIMEOUT_SECONDS
        self._http = http

    def synthesize(self, text: str, language: str) -> TTSResult:
        if not self._key:
            raise TTSError("config", "OPENAI_API_KEY is not set")
        if language not in INITIAL_VOICE_SCOPE:
            raise TTSError("unsupported_language", f"Server TTS is only set up for Hindi/English, not '{language}'")
        if not text.strip():
            raise TTSError("provider", "nothing to say")
        body = json.dumps({"model": self.model, "voice": self.voice, "input": text[:1500], "response_format": "mp3"}).encode()
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        try:
            status, data = self._http(URL, headers, body, self.timeout)
        except HttpFailure as exc:
            raise TTSError(exc.kind, "TTS request failed", retryable=True) from None
        if status in (401, 403):
            raise TTSError("config", "TTS rejected the credentials")
        if status == 429 or status >= 500:
            raise TTSError("provider", f"TTS unavailable ({status})", retryable=True)
        if status >= 400 or not data:
            raise TTSError("provider", f"TTS rejected the request ({status})")
        return TTSResult(data, "audio/mpeg", self.name)
