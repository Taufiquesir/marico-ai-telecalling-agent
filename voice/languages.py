"""Language facts for the voice layer. Voice is only claimed for the initial scope (Hindi, English, Hinglish)."""
from __future__ import annotations

from agent.language import EN, HI, HINGLISH, LANGUAGE_NAMES

BCP47 = {HI: "hi-IN", EN: "en-IN", HINGLISH: "hi-IN", "mr": "mr-IN", "gu": "gu-IN", "ta": "ta-IN", "te": "te-IN",
         "kn": "kn-IN", "ml": "ml-IN", "bn": "bn-IN", "as": "as-IN", "or": "or-IN"}
INITIAL_VOICE_SCOPE = frozenset({HI, EN, HINGLISH})
# Code sent to server-side STT engines. Only the initial scope is mapped; others are refused, not guessed.
SERVER_STT_CODE = {HI: "hi", HINGLISH: "hi", EN: "en"}


def voice_tier(language: str) -> str:
    """'initial' = in scope for Phase 3 (still not verified live); 'unverified' = text mode recommended."""
    return "initial" if language in INITIAL_VOICE_SCOPE else "unverified"


def bcp47(language: str) -> str:
    return BCP47.get(language, "en-IN")


_REPEAT = {
    HI: "Maaf kijiye ji, aawaz saaf nahi aayi. Kya aap dobara bol sakte hain?",
    HINGLISH: "Sorry ji, aawaz clear nahi aayi. Kya aap dobara bol sakte hain?",
    EN: "Sorry, I could not hear that clearly. Could you please repeat?",
}


def repeat_prompt(language: str) -> str:
    """Fixed 'please repeat' line (no model call). Languages outside the initial scope get English."""
    return _REPEAT.get(language, _REPEAT[EN])


def language_name(code: str) -> str:
    return LANGUAGE_NAMES.get(code, code)
