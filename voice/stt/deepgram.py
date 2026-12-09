"""Deepgram pre-recorded transcription (REST). Reports a real per-transcript confidence.

NOT verified against the live service in this project (no key was available).
"""
from __future__ import annotations

import json
import os
import urllib.parse

from voice import config
from voice.http import HttpFailure, HttpPost, post
from voice.languages import SERVER_STT_CODE
from voice.stt.base import SpeechToText, STTError, STTResult

URL = "https://api.deepgram.com/v1/listen"


class DeepgramSTT(SpeechToText):
    name = "deepgram"
    supports_confidence = True

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout: float | None = None,
                 http: HttpPost = post) -> None:
        self._key = api_key or os.getenv("DEEPGRAM_API_KEY")
        self.model = model or os.getenv("MARICO_DEEPGRAM_MODEL", "nova-2")
        self.timeout = timeout or config.PROVIDER_TIMEOUT_SECONDS
        self._http = http

    def transcribe(self, audio: bytes, mime: str, language: str) -> STTResult:
        if not self._key:
            raise STTError("config", "DEEPGRAM_API_KEY is not set")
        code = SERVER_STT_CODE.get(language)
        if code is None:
            raise STTError("unsupported_language", f"No server STT mapping for language '{language}'")
        if not audio:
            raise STTError("bad_audio", "empty audio")
        query = urllib.parse.urlencode({"model": self.model, "language": code, "punctuate": "true", "smart_format": "true"})
        headers = {"Authorization": f"Token {self._key}", "Content-Type": mime.split(";")[0] or "audio/webm"}
        try:
            status, body = self._http(f"{URL}?{query}", headers, audio, self.timeout)
        except HttpFailure as exc:
            raise STTError(exc.kind, "Deepgram request failed", retryable=True) from None
        if status == 429 or status >= 500:
            raise STTError("provider", f"Deepgram unavailable ({status})", retryable=True)
        if status in (401, 403):
            raise STTError("config", "Deepgram rejected the credentials")
        if status >= 400:
            raise STTError("bad_audio", f"Deepgram rejected the audio ({status})")
        try:
            alt = json.loads(body)["results"]["channels"][0]["alternatives"][0]
            text = str(alt.get("transcript", "")).strip()
            conf = alt.get("confidence")
            return STTResult(text, float(conf) if conf is not None else None, code, self.name)
        except (KeyError, IndexError, ValueError, TypeError):
            raise STTError("provider", "Unexpected Deepgram response") from None
