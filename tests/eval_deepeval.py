"""DeepEval RAG evaluation runner for the 70-question English variation benchmark."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from deepeval import evaluate
from deepeval.evaluate.configs import CacheConfig
from deepeval.metrics import (
    AnswerRelevancyMetric,
    ContextualRelevancyMetric,
    FaithfulnessMetric,
)
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agents.issue_understanding import IssueUnderstandingService
from agents.service_desk_agent import ServiceDeskAgent
from api_clients.llm_client import LLMClient
from api_clients.mock_ticket_client import MockTicketClient
from config import get_settings
from database.conversation_store import ConversationStore
from rag.embeddings import create_embedding_provider
from rag.reranker import DocumentReranker
from rag.retriever import HybridRetriever
from rag.solution_validator import SolutionValidator
from rag.vector_store import ChromaVectorStore
from services.conversation_service import ConversationService
from services.ticket_service import TicketService
from tests.eval_dataset_70 import EVAL_QUESTIONS_70
from tools.knowledge_search import KnowledgeSearchTool
from tools.ticket_creation import TicketCreationTool


class AzureFoundryDeepEvalLLM(DeepEvalBaseLLM):
    """DeepEval LLM judge adapter backed by the configured Azure OpenAI / Foundry endpoint."""

    def __init__(self, llm_client: LLMClient, model_name: str) -> None:
        self._llm = llm_client
        self._model_name = model_name

    def load_model(self):
        return self._llm

    def generate(self, prompt: str) -> str:
        return asyncio.run(self.a_generate(prompt))

    async def a_generate(self, prompt: str) -> str:
        return await self._llm.chat_text(
            system_prompt="You are an objective evaluation judge. Follow instructions precisely.",
            user_prompt=prompt,
            temperature=0.0,
        )

    def get_model_name(self) -> str:
        return self._model_name


async def build_test_cases(limit: int | None = None) -> tuple[list[LLMTestCase], list[LLMTestCase]]:
    """Run the 70-question dataset through ServiceDeskAgent (with MockTicketClient) and split RAG vs non-RAG."""
    cfg = get_settings()
    llm_client = LLMClient(cfg)
    embedding_provider = create_embedding_provider(cfg)
    vector_store = ChromaVectorStore(
        persist_directory=cfg.chroma_db_path,
        collection_name=cfg.chroma_collection,
        embedding_provider=embedding_provider,
    )
    retriever = HybridRetriever(vector_store=vector_store)
    reranker = DocumentReranker()
    knowledge_tool = KnowledgeSearchTool(
        retriever=retriever,
        reranker=reranker,
        stackexchange_client=None,
        top_k=cfg.retrieval_top_k,
        top_n=cfg.rerank_top_n,
        min_local_score=cfg.min_relevance_threshold,
    )
    tmp_db = PROJECT_ROOT / "data" / "deepeval_tmp.db"
    if tmp_db.exists():
        tmp_db.unlink()

    agent = ServiceDeskAgent(
        issue_understanding=IssueUnderstandingService(llm_client=llm_client),
        knowledge_tool=knowledge_tool,
        solution_validator=SolutionValidator(
            llm_client=llm_client,
            min_relevance_threshold=cfg.min_relevance_threshold,
        ),
        ticket_tool=TicketCreationTool(TicketService(MockTicketClient())),
        conversation_service=ConversationService(
            ConversationStore(f"sqlite:///{tmp_db.as_posix()}")
        ),
        llm_client=llm_client,
    )

    items = EVAL_QUESTIONS_70[:limit] if limit else EVAL_QUESTIONS_70
    rag_cases: list[LLMTestCase] = []
    non_rag_cases: list[LLMTestCase] = []

    for item in items:
        cid = f"deepeval-{item.id}"
        res = await agent.handle_message(
            user_id="deepeval_user",
            conversation_id=cid,
            message=item.question,
        )

        retrieval_context: list[str] = []
        if res.document_ids:
            all_chunks = vector_store.get_all_chunks()
            doc_set = set(res.document_ids)
            retrieval_context = [c.content for c in all_chunks if c.metadata.document_id in doc_set][:4]

        case = LLMTestCase(
            input=item.question,
            actual_output=res.reply,
            retrieval_context=retrieval_context or ["No applicable KB document matched."],
            additional_metadata={
                "id": item.id,
                "tier": item.tier,
                "action_taken": res.action_taken,
                "expected_kb_id": item.expected_kb_id,
                "actual_doc_ids": res.document_ids or [],
            },
        )
        if res.action_taken == "provide_solution" and retrieval_context:
            rag_cases.append(case)
        else:
            non_rag_cases.append(case)

    if llm_client._client is not None:
        await llm_client._client.close()

    return rag_cases, non_rag_cases


def main() -> None:
    parser = argparse.ArgumentParser(description="Run DeepEval on the 70-question Service Desk dataset.")
    parser.add_argument("--limit", type=int, default=None, help="Optional limit on number of questions.")
    args = parser.parse_args()

    cfg = get_settings()
    if not cfg.has_azure_openai_chat:
        raise RuntimeError("Azure OpenAI chat deployment must be configured in .env to run DeepEval LLM metrics.")

    rag_cases, non_rag_cases = asyncio.run(build_test_cases(limit=args.limit))
    judge = AzureFoundryDeepEvalLLM(LLMClient(cfg), cfg.azure_openai_chat_deployment)
    cache_cfg = CacheConfig(use_cache=False, write_cache=False)

    if rag_cases:
        print(f"\nEvaluating {len(rag_cases)} RAG solution cases...")
        rag_metrics = [
            AnswerRelevancyMetric(threshold=0.7, model=judge, include_reason=True),
            FaithfulnessMetric(threshold=0.7, model=judge, include_reason=True),
            ContextualRelevancyMetric(threshold=0.4, model=judge, include_reason=True),
        ]
        evaluate(test_cases=rag_cases, metrics=rag_metrics, cache_config=cache_cfg)

    if non_rag_cases:
        print(f"\nEvaluating {len(non_rag_cases)} Clarification / Ticket cases...")
        non_rag_metrics = [
            AnswerRelevancyMetric(threshold=0.5, model=judge, include_reason=True),
        ]
        evaluate(test_cases=non_rag_cases, metrics=non_rag_metrics, cache_config=cache_cfg)


if __name__ == "__main__":
    main()
