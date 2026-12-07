"""Tests for pre-generation solution validation and anti-hallucination rules."""

from __future__ import annotations

import pytest

from rag.solution_validator import SolutionValidator
from schemas.issue_schema import ExtractedIssue
from schemas.retrieval_schema import DocumentMetadata, KnowledgeSearchResult, RetrievedChunk


@pytest.mark.asyncio
async def test_valid_solution_returns_provide_solution() -> None:
    validator = SolutionValidator(llm_client=None, min_relevance_threshold=0.35)
    issue = ExtractedIssue(normalized_issue="Laptop running slowly", device="Laptop")
    chunk = RetrievedChunk(
        chunk_id="KB-001::chunk_0",
        content="1. Restart your laptop.\n2. Open Task Manager and close heavy apps.",
        metadata=DocumentMetadata(document_id="KB-001", title="Slow Laptop Fix", approved=True),
        rerank_score=0.82,
    )
    search_res = KnowledgeSearchResult(status="success", chunks=[chunk], top_score=0.82)
    val = await validator.validate(issue, search_res)

    assert val.solution_available is True
    assert val.next_action == "provide_solution"
    assert val.document_ids == ["KB-001"]


@pytest.mark.asyncio
async def test_irrelevant_or_low_score_triggers_ticket_creation() -> None:
    validator = SolutionValidator(llm_client=None, min_relevance_threshold=0.35)
    issue = ExtractedIssue(normalized_issue="SAP ERP 503 error", application="SAP")
    chunk = RetrievedChunk(
        chunk_id="KB-002::chunk_0",
        content="1. Open Outlook in Safe Mode.",
        metadata=DocumentMetadata(document_id="KB-002", title="Outlook Not Opening", approved=True),
        rerank_score=0.22,
    )
    search_res = KnowledgeSearchResult(status="success", chunks=[chunk], top_score=0.22)
    val = await validator.validate(issue, search_res)

    assert val.solution_available is False
    assert val.next_action == "create_ticket"


@pytest.mark.asyncio
async def test_retrieval_error_triggers_report_system_error() -> None:
    validator = SolutionValidator(llm_client=None)
    issue = ExtractedIssue(normalized_issue="Outlook crash")
    search_res = KnowledgeSearchResult(status="error", error_message="ChromaDB offline")
    val = await validator.validate(issue, search_res)

    assert val.solution_available is False
    assert val.next_action == "report_system_error"


@pytest.mark.asyncio
async def test_ambiguous_issue_asks_clarification() -> None:
    validator = SolutionValidator(llm_client=None)
    issue = ExtractedIssue(
        normalized_issue="not working",
        is_ambiguous=True,
        missing_information=["device_or_application"],
    )
    search_res = KnowledgeSearchResult(status="no_results")
    val = await validator.validate(issue, search_res)

    assert val.solution_available is False
    assert val.next_action == "ask_clarification"
