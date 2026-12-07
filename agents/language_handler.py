"""Bilingual English and Arabic language detection and preference management."""

from __future__ import annotations

import re
from typing import Literal

from schemas.issue_schema import LanguageCode

_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-z]")


def detect_language(text: str) -> LanguageCode:
    """Detect whether text is English, Arabic, or Mixed without manual selection."""
    ar_count = len(_ARABIC_CHAR_RE.findall(text))
    en_count = len(_LATIN_CHAR_RE.findall(text))
    total = ar_count + en_count
    if total == 0:
        return LanguageCode.ENGLISH
    ar_ratio = ar_count / total
    if ar_ratio >= 0.75:
        return LanguageCode.ARABIC
    if ar_ratio <= 0.15:
        return LanguageCode.ENGLISH
    return LanguageCode.MIXED


def resolve_preferred_language(
    detected: LanguageCode,
    previous_preference: Literal["en", "ar"] | None,
    text: str,
) -> Literal["en", "ar"]:
    """Determine response language ('en' or 'ar') while maintaining preference across turns."""
    if detected == LanguageCode.ARABIC:
        return "ar"
    if detected == LanguageCode.ENGLISH:
        return "en"
    # Mixed language: if Arabic characters are substantial, prefer Arabic unless user previously chose English
    ar_count = len(_ARABIC_CHAR_RE.findall(text))
    en_count = len(_LATIN_CHAR_RE.findall(text))
    if previous_preference in {"en", "ar"} and abs(ar_count - en_count) < 5:
        return previous_preference
    return "ar" if ar_count >= en_count else "en"
