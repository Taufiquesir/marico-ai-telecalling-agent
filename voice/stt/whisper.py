"""OpenAI Whisper transcription (REST). This API gives NO overall confidence score, so none is reported.

NOT verified against the live service in this project (no key was available).
"""
from __future__ import annotations

import json
import os
import uuid

from voice import config
from voice.http import HttpFailure, HttpPost, post
from voice.languages import SERVER_STT_CODE
from voice.stt.base import SpeechToText, STTError, STTResult

URL = "https://api.openai.com/v1/audio/transcriptions"
_EXT = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/wav": "wav", "audio/x-wav": "wav", "audio/mpeg": "mp3", "audio/mp4": "m4a"}


class WhisperSTT(SpeechToText):
    name = "whisper"
    supports_confidence = False

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout: float | None = None,
                 http: HttpPost = post) -> None:
        self._key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model or os.getenv("MARICO_WHISPER_MODEL", "whisper-1")
        self.timeout = timeout or config.PROVIDER_TIMEOUT_SECONDS
        self._http = http

    def transcribe(self, audio: bytes, mime: str, language: str) -> STTResult:
        if not self._key:
            raise STTError("config", "OPENAI_API_KEY is not set")
        code = SERVER_STT_CODE.get(language)
        if code is None:
            raise STTError("unsupported_language", f"No server STT mapping for language '{language}'")
        if not audio:
            raise STTError("bad_audio", "empty audio")
        boundary = uuid.uuid4().hex
        ext = _EXT.get(mime.split(";")[0], "webm")
        parts = b"".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            for k, v in (("model", self.model), ("language", code), ("response_format", "json")))
        parts += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.{ext}"\r\n'
                  f"Content-Type: {mime.split(';')[0]}\r\n\r\n").encode() + audio + f"\r\n--{boundary}--\r\n".encode()
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": f"multipart/form-data; boundary={boundary}"}
        try:
            status, body = self._http(URL, headers, parts, self.timeout)
        except HttpFailure as exc:
            raise STTError(exc.kind, "Whisper request failed", retryable=True) from None
        if status == 429 or status >= 500:
            raise STTError("provider", f"Whisper unavailable ({status})", retryable=True)
        if status in (401, 403):
            raise STTError("config", "Whisper rejected the credentials")
        if status >= 400:
            raise STTError("bad_audio", f"Whisper rejected the audio ({status})")
        try:
            return STTResult(str(json.loads(body)["text"]).strip(), None, code, self.name)
        except (KeyError, ValueError, TypeError):
            raise STTError("provider", "Unexpected Whisper response") from None
