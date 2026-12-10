"""Voice/API settings, all from environment variables (no credentials in code)."""
from __future__ import annotations

import os


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


STT_PROVIDER = os.getenv("MARICO_STT_PROVIDER", "browser")       # browser | deepgram | whisper | none
TTS_PROVIDER = os.getenv("MARICO_TTS_PROVIDER", "browser")       # browser | openai | none
PROVIDER_TIMEOUT_SECONDS = _f("MARICO_VOICE_TIMEOUT_SECONDS", 15)
# Confidence gates apply ONLY when the STT provider really returns a confidence score.
MIN_STT_CONFIDENCE = _f("MARICO_STT_MIN_CONFIDENCE", 0.50)
MIN_STT_CONFIDENCE_CONFIRMATION = _f("MARICO_STT_MIN_CONFIDENCE_CONFIRMATION", 0.80)
MAX_AUDIO_BYTES = int(_f("MARICO_MAX_AUDIO_BYTES", 2_000_000))
MIN_AUDIO_BYTES = int(_f("MARICO_MIN_AUDIO_BYTES", 800))          # shorter than this is treated as no speech
RECONNECT_GRACE_SECONDS = _f("MARICO_RECONNECT_GRACE_SECONDS", 45)
MAX_FINISHED_CALLS_KEPT = int(_f("MARICO_MAX_FINISHED_CALLS", 200))
ALLOWED_ORIGINS = [o.strip() for o in os.getenv(
    "MARICO_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000").split(",") if o.strip()]
