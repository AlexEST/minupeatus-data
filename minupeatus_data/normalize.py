"""Search normalization, TZ Appendix A. The app applies the same rules to the user's query.

The rules are heuristic on purpose: the usual Russian spelling of an Estonian name must find it
("Йыхви" finds "Jõhvi"); false matches are acceptable, misses are not.
"""

from __future__ import annotations

import unicodedata

ESTONIAN_TO_LATIN = {"õ": "o", "ä": "a", "ö": "o", "ü": "u", "š": "s", "ž": "z"}
CYRILLIC_TO_LATIN = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "jo", "ж": "z",
    "з": "z", "и": "i", "й": "j", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
    "ч": "ts", "ш": "s", "щ": "s", "ы": "o", "э": "e", "ю": "ju", "ъ": "", "ь": "",
}
CYRILLIC_VOWELS = frozenset("аеёиоуыэюя")
SIGNS = frozenset("ьъ")
YA = "я"
YA_AFTER_VOWEL_OR_SIGN = "ja"
YA_AFTER_CONSONANT = "a"
FINAL_SUBSTITUTIONS = {"j": "i", "y": "i"}


def _ya(previous: str | None) -> str:
    if previous is None or previous in CYRILLIC_VOWELS or previous in SIGNS:
        return YA_AFTER_VOWEL_OR_SIGN
    return YA_AFTER_CONSONANT


def _to_latin(word: str) -> str:
    out: list[str] = []
    for i, ch in enumerate(word):
        if ch == YA:
            out.append(_ya(word[i - 1] if i > 0 else None))
        else:
            out.append(CYRILLIC_TO_LATIN.get(ch, ESTONIAN_TO_LATIN.get(ch, ch)))
    return "".join(out)


def _collapse_repeated_letters(text: str) -> str:
    out: list[str] = []
    for ch in text:
        if out and ch == out[-1] and ch.isalpha():
            continue
        out.append(ch)
    return "".join(out)


def normalize(text: str) -> str:
    lowered = unicodedata.normalize("NFC", text).lower()
    words = "".join(ch if ch.isalnum() else " " for ch in lowered).split()
    latin = " ".join(_to_latin(word) for word in words)
    substituted = "".join(FINAL_SUBSTITUTIONS.get(ch, ch) for ch in latin)
    return _collapse_repeated_letters(substituted)
