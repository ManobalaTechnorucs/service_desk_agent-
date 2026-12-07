"""Tests for English, Arabic, dialect, informal, and mixed-language understanding."""

from __future__ import annotations

import pytest

from agents.issue_understanding import IssueUnderstandingService
from agents.language_handler import detect_language
from schemas.issue_schema import ConversationState, LanguageCode, MessageIntent


@pytest.mark.parametrize(
    "text,expected_lang",
    [
        ("My laptop is running slowly.", LanguageCode.ENGLISH),
        ("جهاز الكمبيوتر المحمول الخاص بي بطيء جدًا", LanguageCode.ARABIC),
        ("اللابتوب يعلق كثير", LanguageCode.ARABIC),
        ("My laptop بطيء", LanguageCode.MIXED),
    ],
)
def test_language_detection_without_manual_selection(text: str, expected_lang: LanguageCode) -> None:
    assert detect_language(text) == expected_lang


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "user_input",
    [
        "My laptop is running slowly.",
        "Laptop very slow please help.",
        "My system is hanging frequently.",
        "Why is my computer lagging?",
        "Laptop not working fast.",
        "جهاز الكمبيوتر المحمول الخاص بي بطيء جدًا",
        "اللابتوب يعلق كثير",
        "My laptop بطيء",
    ],
)
async def test_all_laptop_slow_variants_map_to_performance_query(user_input: str) -> None:
    svc = IssueUnderstandingService(llm_client=None)
    state = ConversationState(conversation_id="c1", user_id="u1")
    extracted = await svc.analyze(user_input, state)

    assert extracted.intent == MessageIntent.IT_ISSUE
    assert "laptop" in extracted.english_search_query.lower()
    assert "slow" in extracted.english_search_query.lower() or "performance" in extracted.english_search_query.lower()
    assert extracted.is_ambiguous is False
