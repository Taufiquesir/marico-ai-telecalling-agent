"""Provider abstraction tests: request shapes, response parsing and error mapping with a FAKE HTTP layer.

Nothing here talks to Deepgram or OpenAI; it proves our adapters, not the services.
"""
from __future__ import annotations

import json

import pytest

from voice.http import HttpFailure
from voice.languages import bcp47, repeat_prompt, voice_tier
from voice.stt.base import STTError
from voice.stt.browser import BrowserSTT
from voice.stt.deepgram import DeepgramSTT
from voice.stt.provider import DisabledSTT, get_stt_provider
from voice.stt.whisper import WhisperSTT
from voice.tts.base import TTSError
from voice.tts.browser import BrowserTTS
from voice.tts.openai_tts import OpenAITTS
from voice.tts.provider import DisabledTTS, get_tts_provider

SECRET = "sk-test-SECRET-123"


class FakeHttp:
    def __init__(self, status=200, body=b"", raises=None):
        self.status, self.body, self.raises, self.calls = status, body, raises, []

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, headers, body, timeout))
        if self.raises:
            raise self.raises
        return self.status, self.body


def dg_body(text="namaste", conf=0.91):
    return json.dumps({"results": {"channels": [{"alternatives": [{"transcript": text, "confidence": conf}]}]}}).encode()


def test_deepgram_success_reports_a_real_confidence_and_builds_the_request():
    http = FakeHttp(200, dg_body("das pieces", 0.88))
    res = DeepgramSTT("dg-key", http=http).transcribe(b"AUDIO", "audio/webm;codecs=opus", "hinglish")
    url, headers, body, timeout = http.calls[0]
    assert (res.text, res.confidence, res.provider, res.language) == ("das pieces", 0.88, "deepgram", "hi")
    assert "language=hi" in url and url.startswith("https://") and headers["Authorization"] == "Token dg-key"
    assert headers["Content-Type"] == "audio/webm" and body == b"AUDIO" and timeout > 0
    assert DeepgramSTT.supports_confidence is True


def test_whisper_never_claims_a_confidence():
    http = FakeHttp(200, json.dumps({"text": " ten pieces "}).encode())
    res = WhisperSTT("wh-key", http=http).transcribe(b"AUDIO", "audio/webm", "en")
    assert res.text == "ten pieces" and res.confidence is None and WhisperSTT.supports_confidence is False
    url, headers, body, _ = http.calls[0]
    assert headers["Authorization"] == "Bearer wh-key" and b'name="language"\r\n\r\nen' in body and b"AUDIO" in body


@pytest.mark.parametrize("cls,key", [(DeepgramSTT, "DEEPGRAM_API_KEY"), (WhisperSTT, "OPENAI_API_KEY")])
def test_stt_errors_are_mapped_safely(cls, key, monkeypatch):
    monkeypatch.delenv(key, raising=False)
    with pytest.raises(STTError) as e:
        cls(http=FakeHttp()).transcribe(b"x", "audio/webm", "hi")
    assert e.value.kind == "config"
    for status, kind, retry in ((401, "config", False), (429, "provider", True), (503, "provider", True), (400, "bad_audio", False)):
        with pytest.raises(STTError) as e:
            cls(SECRET, http=FakeHttp(status, b"{}")).transcribe(b"x", "audio/webm", "hi")
        assert (e.value.kind, e.value.retryable) == (kind, retry) and SECRET not in str(e.value)
    for failure in ("timeout", "connection"):
        with pytest.raises(STTError) as e:
            cls(SECRET, http=FakeHttp(raises=HttpFailure(failure))).transcribe(b"x", "audio/webm", "hi")
        assert e.value.kind == failure and e.value.retryable and SECRET not in str(e.value)
    with pytest.raises(STTError) as e:
        cls(SECRET, http=FakeHttp(200, b"not json")).transcribe(b"x", "audio/webm", "hi")
    assert e.value.kind == "provider"


@pytest.mark.parametrize("cls", [DeepgramSTT, WhisperSTT])
def test_stt_refuses_languages_outside_the_initial_scope_and_empty_audio(cls):
    http = FakeHttp(200, b"{}")
    with pytest.raises(STTError) as e:
        cls(SECRET, http=http).transcribe(b"x", "audio/webm", "ta")
    assert e.value.kind == "unsupported_language" and http.calls == []
    with pytest.raises(STTError) as e:
        cls(SECRET, http=http).transcribe(b"", "audio/webm", "hi")
    assert e.value.kind == "bad_audio"


def test_openai_tts_success_and_errors():
    http = FakeHttp(200, b"MP3DATA")
    res = OpenAITTS("tts-key", http=http).synthesize("Namaste ji", "hi")
    url, headers, body, _ = http.calls[0]
    assert (res.audio, res.mime) == (b"MP3DATA", "audio/mpeg") and headers["Authorization"] == "Bearer tts-key"
    assert json.loads(body)["input"] == "Namaste ji" and "tts-key" not in body.decode()
    for status, kind in ((401, "config"), (429, "provider"), (500, "provider"), (400, "provider")):
        with pytest.raises(TTSError) as e:
            OpenAITTS(SECRET, http=FakeHttp(status, b"x")).synthesize("hi", "en")
        assert e.value.kind == kind and SECRET not in str(e.value)
    with pytest.raises(TTSError) as e:
        OpenAITTS(SECRET, http=FakeHttp(raises=HttpFailure("timeout"))).synthesize("hi", "en")
    assert e.value.kind == "timeout" and e.value.retryable
    with pytest.raises(TTSError) as e:
        OpenAITTS(SECRET, http=FakeHttp(200, b"x")).synthesize("வணக்கம்", "ta")
    assert e.value.kind == "unsupported_language"


def test_credentials_come_only_from_the_environment(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "from-env")
    http = FakeHttp(200, dg_body())
    DeepgramSTT(http=http).transcribe(b"x", "audio/webm", "hi")
    assert http.calls[0][1]["Authorization"] == "Token from-env"


def test_provider_selection_and_client_side_providers():
    assert isinstance(get_stt_provider("browser"), BrowserSTT) and isinstance(get_stt_provider("none"), DisabledSTT)
    assert isinstance(get_stt_provider("DEEPGRAM"), DeepgramSTT) and isinstance(get_stt_provider("whisper"), WhisperSTT)
    assert isinstance(get_tts_provider("browser"), BrowserTTS) and isinstance(get_tts_provider("openai"), OpenAITTS)
    assert isinstance(get_tts_provider("none"), DisabledTTS)
    for bad in (lambda: get_stt_provider("azure"), lambda: get_tts_provider("festival")):
        with pytest.raises(ValueError):
            bad()
    with pytest.raises(STTError) as e:
        BrowserSTT().transcribe(b"x", "audio/webm", "hi")
    assert e.value.kind == "client_side" and BrowserSTT.server_side is False
    with pytest.raises(TTSError):
        BrowserTTS().synthesize("x", "hi")


def test_language_facts_do_not_overclaim():
    assert [voice_tier(c) for c in ("hi", "en", "hinglish")] == ["initial"] * 3
    assert all(voice_tier(c) == "unverified" for c in ("ta", "te", "mr", "gu", "kn", "ml", "bn", "as", "or"))
    assert bcp47("ta") == "ta-IN" and bcp47("hinglish") == "hi-IN" and "dobara" in repeat_prompt("hi")
    assert repeat_prompt("ta") == repeat_prompt("en")
