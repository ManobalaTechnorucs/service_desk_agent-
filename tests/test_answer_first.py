"""Regression tests for Answer-First troubleshooting across English and Arabic."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_conversation import _build_test_agent
from tests.test_semantic_e2e import _build_live_semantic_agent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query,expected_lang,expected_doc",
    [
        ("My system is slow", "en", "KB-001"),
        ("Laptop very slow please help", "en", "KB-001"),
        ("Outlook not opening", "en", "KB-002"),
        ("اللابتوب بطيء ويعلق", "ar", "KB-001"),
    ],
)
async def test_direct_troubleshooting_without_clarification(
    tmp_path: Path,
    query: str,
    expected_lang: str,
    expected_doc: str,
) -> None:
    agent = _build_test_agent(tmp_path)
    res = await agent.handle_message(
        user_id="af_u1",
        conversation_id=f"af_{query[:10]}",
        message=query,
    )
    assert res.action_taken == "provide_solution"
    assert res.preferred_language == expected_lang
    assert expected_doc in (res.document_ids or [])
    lower_reply = res.reply.lower()
    for forbidden_q in ["what is your ram", "which model", "how long has", "operating system version"]:
        assert forbidden_q not in lower_reply


@pytest.mark.asyncio
async def test_vague_input_asks_single_question_and_does_not_repeat_known_device(tmp_path: Path) -> None:
    agent = _build_test_agent(tmp_path)

    # Empty context + vague message -> single question
    r1 = await agent.handle_message(user_id="af_v", conversation_id="af_vc1", message="it is not working")
    assert r1.action_taken == "ask_clarification"
    assert r1.reply.count("?") <= 1

    # Known device in state + vague follow-up -> does not re-ask for device
    state = agent.conversation_service.get_or_create(user_id="af_v", conversation_id="af_vc2")
    state.device = "Laptop"
    agent.conversation_service.save(state)
    r2 = await agent.handle_message(user_id="af_v", conversation_id="af_vc2", message="help me")
    assert r2.action_taken == "ask_clarification"
    assert "device" not in r2.reply.lower()


@pytest.mark.asyncio
async def test_multi_turn_solution_failed_requires_confirmation_before_ticket(tmp_path: Path) -> None:
    agent = _build_test_agent(tmp_path)

    r1 = await agent.handle_message(user_id="af_mt", conversation_id="af_mt1", message="My system is slow")
    assert r1.action_taken == "provide_solution"

    r2 = await agent.handle_message(user_id="af_mt", conversation_id="af_mt1", message="still not working")
    assert r2.action_taken == "pending_ticket_confirmation"
    assert r2.ticket is None

    r3 = await agent.handle_message(user_id="af_mt", conversation_id="af_mt1", message="Confirm & Send")
    assert r3.action_taken == "create_ticket"
    assert r3.ticket is not None and r3.ticket.success is True


@pytest.mark.asyncio
async def test_insufficient_kb_prepares_ticket_without_inventing_steps(tmp_path: Path) -> None:
    agent = _build_test_agent(tmp_path)
    res = await agent.handle_message(
        user_id="af_unk",
        conversation_id="af_unk1",
        message="SAP ERP error 503 on finance module",
    )
    assert res.action_taken == "pending_ticket_confirmation"
    assert res.ticket is None
    assert res.ticket_draft is not None


@pytest.mark.asyncio
async def test_live_llm_answer_first_for_system_slow_en_and_ar(tmp_path: Path) -> None:
    agent, _ = _build_live_semantic_agent(tmp_path)

    r_en = await agent.handle_message(
        user_id="live_af_en",
        conversation_id="live_af_c1",
        message="My system is slow",
    )
    assert r_en.action_taken == "provide_solution"
    assert "KB-001" in (r_en.document_ids or [])

    r_ar = await agent.handle_message(
        user_id="live_af_ar",
        conversation_id="live_af_c2",
        message="النظام بطيء جداً",
    )
    assert r_ar.action_taken == "provide_solution"
    assert r_ar.preferred_language == "ar"
    assert "KB-001" in (r_ar.document_ids or [])
