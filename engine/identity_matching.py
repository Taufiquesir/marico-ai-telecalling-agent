"""Deterministic, script-aware business-name matching for retailer identity verification.

Speech recognition may return the shop name in Devanagari ("मॉडर्न किराना स्टोर"), in Latin ("Modern Kirana Store")
or a mix, with spelling variations. This module compares names by *sound-alike keys*, not by raw strings:

1. normalise Unicode (NFKC), drop zero-width characters, punctuation, possessives and extra spaces;
2. transliterate Devanagari to a rough Latin form (the inherent "a" is dropped, matras become vowels);
3. fold common spelling variants (ph/f, w/v, sh/s, double letters, aa/a, ee/i, oo/u ...);
4. ignore honorifics (ji, sir, bhai ...) and generic business words (store, traders, kirana ...) in BOTH scripts.

Comparison rules (conservative; a doubtful result is PARTIAL or MISMATCH, never MATCH):
* Latin vs Latin: equal sound-alike key, or (for long words only, 6+ letters) one letter of difference.
* Anything involving Devanagari: same consonant skeleton AND same i/u vowel pattern. Devanagari often drops
  English vowels ("मॉडर्न" for "Modern"), so e/o/a are not compared across scripts.
* Every distinctive word the person said must match a distinctive word of the registered name.

Known limitation: across scripts, names that differ only in a/e/o vowels (for example Gupta / Gupte) are
indistinguishable. This only matters for the first-level identity check; orders still need explicit consent.

Statuses: MATCH (verified), PARTIAL (some words matched, some did not), MISMATCH (nothing matched),
NO_NAME (nothing distinctive was said, e.g. only "ji" or "store").
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable

from config.business_rules import GENERIC_BUSINESS_TOKENS, HONORIFIC_TOKENS

MATCH, PARTIAL, MISMATCH, NO_NAME = "MATCH", "PARTIAL", "MISMATCH", "NO_NAME"

_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)
_POSSESSIVE = re.compile(r"['’]s\b", re.I)

# ---------------------------------------------------------------- Devanagari transliteration
_INDEPENDENT_VOWELS = {"अ": "", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri", "ए": "e", "ऐ": "e",
                       "ओ": "o", "औ": "o", "ऑ": "o", "ऍ": "e"}
_MATRAS = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "e", "ो": "o", "ौ": "o",
           "ॉ": "o", "ॅ": "e"}
_CONSONANTS = {"क": "k", "ख": "k", "ग": "g", "घ": "g", "ङ": "n", "च": "c", "छ": "c", "ज": "j", "झ": "j", "ञ": "n",
               "ट": "t", "ठ": "t", "ड": "d", "ढ": "d", "ण": "n", "त": "t", "थ": "t", "द": "d", "ध": "d", "न": "n",
               "प": "p", "फ": "f", "ब": "b", "भ": "b", "म": "m", "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
               "श": "s", "ष": "s", "स": "s", "ह": "h"}
_NASAL = "ंँ"            # anusvara, chandrabindu
_IGNORED = "ः़्"         # visarga, nukta, halant (the inherent vowel is never written, so halant needs no action)
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def has_devanagari(text: str) -> bool:
    return bool(_DEVANAGARI.search(text))


def _translit_devanagari(text: str) -> str:
    out: list[str] = []
    for ch in unicodedata.normalize("NFD", text):
        if ch in _CONSONANTS:
            out.append(_CONSONANTS[ch])
        elif ch in _INDEPENDENT_VOWELS:
            out.append(_INDEPENDENT_VOWELS[ch])
        elif ch in _MATRAS:
            out.append(_MATRAS[ch])
        elif ch in _NASAL:
            out.append("n")
        elif ch in _IGNORED:
            continue
        elif "०" <= ch <= "९":
            out.append(str(ord(ch) - ord("०")))       # Devanagari digits ("ए१" for "A1")
        elif "ऀ" <= ch <= "ॿ":
            continue                                  # other signs: ignore
        else:
            out.append(ch)
    return "".join(out)


# ---------------------------------------------------------------- normalisation and keys
def normalise_text(text: str) -> str:
    """Unicode-normalise, casefold, remove punctuation / possessives / zero-width marks, collapse whitespace."""
    s = unicodedata.normalize("NFKC", str(text or "")).translate(_ZERO_WIDTH)
    s = _POSSESSIVE.sub("", s).casefold()
    s = "".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in s)
    return re.sub(r"\s+", " ", s).strip()


def name_tokens(text: str) -> list[str]:
    """Normalised words of a spoken or registered name."""
    return normalise_text(text).split()


_DIGRAPHS = (("ckh", "k"), ("chh", "c"), ("sch", "s"), ("tch", "c"), ("ph", "f"), ("kh", "k"), ("gh", "g"),
             ("th", "t"), ("dh", "d"), ("bh", "b"), ("jh", "j"), ("ch", "c"), ("sh", "s"), ("ck", "k"),
             ("aa", "a"), ("ee", "i"), ("oo", "u"), ("ai", "e"), ("ay", "e"), ("au", "o"), ("aw", "o"),
             ("w", "v"), ("z", "j"), ("q", "k"), ("x", "ks"))


def _ascii_fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def phonetic_key(token: str) -> str:
    """Sound-alike key: lower Latin, variants folded, doubled letters collapsed, the vowel 'a' removed."""
    s = _translit_devanagari(token) if has_devanagari(token) else token
    s = _ascii_fold(s).lower()
    s = re.sub(r"[^a-z0-9]", "", s)                   # digits are kept: "A1 Stores" is a real registered name
    for old, new in _DIGRAPHS:
        s = s.replace(old, new)
    s = re.sub(r"(.)\1+", r"\1", s)
    return s.replace("a", "")


def _skeleton(key: str) -> str:
    return re.sub(r"[aeiouy]", "", key)


def _i_u_pattern(key: str) -> str:
    return re.sub(r"[^iu]", "", key)


def _levenshtein(a: str, b: str) -> int:
    """Edit distance counting a swap of two neighbouring letters as one edit (Damerau, restricted)."""
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] != b[j - 1]))
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


# ---------------------------------------------------------------- honorifics / generic words in both scripts
_DEV_HONORIFICS = frozenset("जी जि सर भाई भैया साहब साहेब सहाब मैडम मैम श्री श्रीमान श्रीमती मिस्टर मिसेज".split())
_DEV_FILLER = frozenset("और एंड का की के में है हैं से".split())
_GENERIC_SKELETONS = frozenset(_skeleton(phonetic_key(w)) for w in GENERIC_BUSINESS_TOKENS | {"dukan", "bhandar"}
                               if len(_skeleton(phonetic_key(w))) >= 2)
_HONORIFIC_SKELETONS = frozenset(_skeleton(phonetic_key(w)) for w in HONORIFIC_TOKENS
                                 if len(_skeleton(phonetic_key(w))) >= 2)


_GENERIC_KEYS = frozenset(phonetic_key(w) for w in GENERIC_BUSINESS_TOKENS | HONORIFIC_TOKENS)


def _is_noise(token: str) -> bool:
    """Honorific or generic business word (never identifies a shop on its own)."""
    if has_devanagari(token):
        if token in _DEV_HONORIFICS or token in _DEV_FILLER:
            return True
        sk = _skeleton(phonetic_key(token))
        return sk in _GENERIC_SKELETONS or sk in _HONORIFIC_SKELETONS
    return token in HONORIFIC_TOKENS or token in GENERIC_BUSINESS_TOKENS or phonetic_key(token) in _GENERIC_KEYS


@dataclass(frozen=True)
class _Tok:
    text: str
    key: str
    devanagari: bool


def _distinctive(name: str) -> list[_Tok]:
    return [_Tok(t, phonetic_key(t), has_devanagari(t)) for t in name_tokens(name)
            if not _is_noise(t) and phonetic_key(t)]


def _tok_match(a: _Tok, b: _Tok) -> bool:
    if a.key == b.key:
        return True
    if a.devanagari or b.devanagari:
        return _skeleton(a.key) == _skeleton(b.key) and len(_skeleton(a.key)) >= 2 and _i_u_pattern(a.key) == _i_u_pattern(b.key)
    return len(a.key) >= 6 and len(b.key) >= 6 and _levenshtein(a.key, b.key) <= 1


def words_match(a: str, b: str) -> bool:
    """Do two single words sound the same (used to check that a stated name was actually said)?"""
    ka, kb = phonetic_key(a), phonetic_key(b)
    return bool(ka and kb) and _tok_match(_Tok(a, ka, has_devanagari(a)), _Tok(b, kb, has_devanagari(b)))


@dataclass(frozen=True)
class NameMatch:
    status: str                       # MATCH | PARTIAL | MISMATCH | NO_NAME
    matched: tuple[str, ...] = ()
    unmatched: tuple[str, ...] = ()

    @property
    def is_match(self) -> bool:
        return self.status == MATCH


def _match_one(stated: list[_Tok], actual: list[_Tok]) -> NameMatch:
    if not stated:
        return NameMatch(NO_NAME)
    if not actual:
        return NameMatch(MISMATCH, (), tuple(t.text for t in stated))
    matched = [s for s in stated if any(_tok_match(s, a) for a in actual)]
    unmatched = [s for s in stated if s not in matched]
    if not unmatched:
        return NameMatch(MATCH, tuple(t.text for t in matched))
    # Recognisers often split or join words ("Maha Laxmi" / "Mahalaxmi"): compare the joined keys as a fallback.
    joined_s, joined_a = "".join(t.key for t in stated), "".join(t.key for t in actual)
    if joined_s == joined_a or (len(joined_s) >= 6 and len(joined_a) >= 6 and not any(t.devanagari for t in stated + actual)
                                and _levenshtein(joined_s, joined_a) <= 1):
        return NameMatch(MATCH, tuple(t.text for t in stated))
    return NameMatch(PARTIAL if matched else MISMATCH, tuple(t.text for t in matched), tuple(t.text for t in unmatched))


_RANK = {MATCH: 3, PARTIAL: 2, MISMATCH: 1, NO_NAME: 0}


def match_name(stated: str, registered: str | Iterable[str]) -> NameMatch:
    """Compare what the person said with the registered name (and any registered aliases)."""
    names = [registered] if isinstance(registered, str) else list(registered)
    stated_toks = _distinctive(stated)
    best = NameMatch(NO_NAME) if not stated_toks else NameMatch(MISMATCH, (), tuple(t.text for t in stated_toks))
    for name in names:
        result = _match_one(stated_toks, _distinctive(name))
        if _RANK[result.status] > _RANK[best.status]:
            best = result
    return best
