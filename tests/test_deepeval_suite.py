"""Pytest validation of the 70-question DeepEval benchmark dataset and agent routing."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.eval_dataset_70 import EVAL_QUESTIONS_70
from tests.test_conversation import _build_test_agent


def test_eval_dataset_has_all_70_questions_and_5_tiers() -> None:
    assert len(EVAL_QUESTIONS_70) == 70
    assert [q.id for q in EVAL_QUESTIONS_70] == list(range(1, 71))
    tiers = {q.tier for q in EVAL_QUESTIONS_70}
    assert tiers == {
        "professional_english",
        "normal_english",
        "basic_english",
        "grammatically_incorrect_english",
        "arabic_influenced_english",
    }


@pytest.mark.asyncio
async def test_all_70_questions_execute_without_errors_or_fabricated_tickets(tmp_path: Path) -> None:
    agent = _build_test_agent(tmp_path)
    for item in EVAL_QUESTIONS_70:
        res = await agent.handle_message(
            user_id="eval_user",
            conversation_id=f"eval_q_{item.id}",
            message=item.question,
        )
        assert res.reply.strip() != ""
        assert res.preferred_language == "en"
        assert res.action_taken in {
            "provide_solution",
            "ask_clarification",
            "create_ticket",
            "pending_ticket_confirmation",
            "pending_security_ticket_confirmation",
        }
        if res.ticket is not None:
            assert res.ticket.is_simulated is True
            assert res.ticket.ticket_id is not None
