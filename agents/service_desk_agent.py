"""Deterministic bilingual IT Service Desk Agent orchestrator."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import structlog

from agents.issue_understanding import IssueUnderstandingService
from api_clients.llm_client import LLMClient
from prompts.solution_generation import SOLUTION_GENERATION_SYSTEM_PROMPT
from rag.solution_validator import SolutionValidator
from schemas.issue_schema import ConversationState, ExtractedIssue, MessageIntent
from schemas.retrieval_schema import RetrievedChunk
from schemas.ticket_schema import TicketResponse
from security.sanitizer import contains_sensitive_secret, redact_sensitive_data, sanitize_untrusted_document
from services.conversation_service import ConversationService
from tools.knowledge_search import KnowledgeSearchTool
from tools.ticket_creation import TicketCreationTool

logger = structlog.get_logger(__name__)

_STEP_LINE_RE = re.compile(r"(?m)^\s*(?:\d+[\.\)]|[١-٩][\.\)])\s+(.+)$")


@dataclass
class AgentTurnResult:
    """Structured result of a single user turn."""

    reply: str
    preferred_language: str
    action_taken: str
    ticket: TicketResponse | None = None
    document_ids: list[str] | None = None


class ServiceDeskAgent:
    """Bilingual (English & Arabic) IT Service Desk Agent."""

    def __init__(
        self,
        *,
        issue_understanding: IssueUnderstandingService,
        knowledge_tool: KnowledgeSearchTool,
        solution_validator: SolutionValidator,
        ticket_tool: TicketCreationTool,
        conversation_service: ConversationService,
        llm_client: LLMClient | None = None,
    ) -> None:
        self.issue_understanding = issue_understanding
        self.knowledge_tool = knowledge_tool
        self.solution_validator = solution_validator
        self.ticket_tool = ticket_tool
        self.conversation_service = conversation_service
        self.llm_client = llm_client

    async def handle_message(
        self,
        *,
        user_id: str,
        conversation_id: str,
        message: str,
        user_access_groups: list[str] | None = None,
    ) -> AgentTurnResult:
        """Process one user message end-to-end with strict state isolation."""
        state = self.conversation_service.get_or_create(
            user_id=user_id,
            conversation_id=conversation_id,
            user_access_groups=user_access_groups,
        )
        safe_message = redact_sensitive_data(message)
        self.conversation_service.append_turn(state, "user", safe_message)

        issue = await self.issue_understanding.analyze(safe_message, state)
        state.preferred_language = issue.preferred_response_language

        if contains_sensitive_secret(message):
            lang = issue.preferred_response_language
            warn_reply = (
                "⚠️ يرجى عدم مشاركة كلمات المرور أو رموز التحقق (OTP) أو مفاتيح الوصول هنا. تم حجب البيانات الحساسة لحماية حسابك.\n"
                "يرجى وصف المشكلة التقنية دون إدراج أي بيانات سرية."
                if lang == "ar"
                else "⚠️ Please never share passwords, OTPs, or secret tokens in chat. Sensitive credentials were automatically redacted for your protection.\n"
                "Please describe your IT issue without including any secrets."
            )
            self.conversation_service.append_turn(state, "assistant", warn_reply)
            return AgentTurnResult(reply=warn_reply, preferred_language=lang, action_taken="blocked_sensitive_secret")

        if issue.is_new_topic:
            self.conversation_service.reset_topic_for_new_issue(state)

        lang = issue.preferred_response_language

        # 1. Prompt injection defense
        if issue.intent == MessageIntent.PROMPT_INJECTION:
            reply = (
                "أعتذر، لا يمكنني تنفيذ هذا الطلب. أنا مساعد مكتب خدمة تكنولوجيا المعلومات ومهمتي مساعدتك في المشكلات التقنية فقط."
                if lang == "ar"
                else "I cannot fulfill that request. I am the IT Service Desk assistant and can only help with IT troubleshooting and support tickets."
            )
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(reply=reply, preferred_language=lang, action_taken="blocked_prompt_injection")

        # 2. Greetings or casual messages (no ticket)
        if issue.intent == MessageIntent.GREETING_OR_CASUAL:
            reply = (
                "أهلاً بك في مكتب خدمة تكنولوجيا المعلومات! كيف يمكنني مساعدتك اليوم في أي مشكلة تقنية؟"
                if lang == "ar"
                else "Hello! Welcome to the IT Service Desk. How can I help you with your IT issue today?"
            )
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(reply=reply, preferred_language=lang, action_taken="greeting")

        # 3. Unrelated non-IT questions (no ticket)
        if issue.intent == MessageIntent.NON_IT_UNRELATED:
            reply = (
                "أعتذر، أختص فقط بمساعدة الموظفين في مشكلات تكنولوجيا المعلومات والأنظمة التقنية. إذا كانت لديك مشكلة تقنية، يسعدني مساعدتك."
                if lang == "ar"
                else "I can only assist with IT and technical support issues. Please let me know if you are experiencing any computer, software, network, or account problem."
            )
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(reply=reply, preferred_language=lang, action_taken="non_it_redirect")

        # 4. Security incident escalation
        if issue.intent == MessageIntent.SECURITY_INCIDENT:
            ticket = await self.ticket_tool.create_support_ticket(
                state=state,
                issue=issue,
                original_user_message=message,
                reason="Potential security incident reported by user; immediate Security Operations escalation required.",
                priority="Urgent",
            )
            state.awaiting_resolution_confirmation = False
            if ticket.success and ticket.ticket_id:
                state.created_ticket_ids.append(ticket.ticket_id)
            self.conversation_service.save(state)
            reply = self._format_security_escalation_reply(lang, ticket)
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(
                reply=reply,
                preferred_language=lang,
                action_taken="security_escalation",
                ticket=ticket,
            )

        # 5. Follow-up: previous solution resolved the issue
        if issue.intent == MessageIntent.FOLLOW_UP_RESOLVED:
            state.solution_worked = True
            state.awaiting_resolution_confirmation = False
            self.conversation_service.save(state)
            reply = (
                "يسعدني أن المشكلة قد حُلّت! لا تتردد في التواصل معي إذا احتجت إلى أي مساعدة تقنية أخرى."
                if lang == "ar"
                else "I'm glad the issue is resolved! Feel free to reach out if you need help with anything else."
            )
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(reply=reply, preferred_language=lang, action_taken="resolved")

        # 6. Follow-up: previous solution failed -> escalate to support ticket
        if issue.intent == MessageIntent.FOLLOW_UP_FAILED:
            state.solution_worked = False
            state.awaiting_resolution_confirmation = False
            ticket = await self.ticket_tool.create_support_ticket(
                state=state,
                issue=issue,
                original_user_message=message,
                reason="Suggested knowledge base troubleshooting steps did not resolve the user's issue.",
                priority="Medium",
            )
            if ticket.success and ticket.ticket_id:
                state.created_ticket_ids.append(ticket.ticket_id)
            self.conversation_service.save(state)
            reply = self._format_ticket_reply(lang, ticket, after_failed_steps=True)
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(
                reply=reply,
                preferred_language=lang,
                action_taken="ticket_created_after_failure",
                ticket=ticket,
            )

        # 7. Active IT Issue or Clarification Answer
        state.current_issue = issue.normalized_issue or message.strip()
        state.normalized_issue = issue.normalized_issue
        if issue.device:
            state.device = issue.device
        if issue.application:
            state.application = issue.application
        if issue.error_codes:
            state.error_messages = list(dict.fromkeys(state.error_messages + issue.error_codes))

        if issue.is_ambiguous and issue.clarification_question:
            state.pending_clarification = issue.clarification_question
            state.pending_missing_fields = issue.missing_information
            self.conversation_service.save(state)
            self.conversation_service.append_turn(state, "assistant", issue.clarification_question)
            return AgentTurnResult(
                reply=issue.clarification_question,
                preferred_language=lang,
                action_taken="ask_clarification",
            )

        state.pending_clarification = None
        state.pending_missing_fields = []

        # Deterministic RAG search + validation
        search_result = self.knowledge_tool.search_knowledge_base(
            issue,
            user_access_groups=state.user_access_groups,
        )
        validation = await self.solution_validator.validate(issue, search_result)

        if validation.next_action == "report_system_error":
            self.conversation_service.save(state)
            reply = (
                "عذراً، خدمة البحث في قاعدة المعرفة غير متاحة حالياً بسبب خطأ تقني. يرجى المحاولة بعد قليل أو التواصل مع فريق الدعم."
                if lang == "ar"
                else "Sorry, the knowledge base retrieval service is currently unavailable due to a system error. Please try again shortly."
            )
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(reply=reply, preferred_language=lang, action_taken="system_error")

        if validation.next_action == "ask_clarification":
            clarify = issue.clarification_question or (
                "هل يمكنك تزويدي بمزيد من التفاصيل حول الجهاز أو التطبيق المتأثر؟"
                if lang == "ar"
                else "Could you provide a bit more detail about the affected device or application?"
            )
            state.pending_clarification = clarify
            state.pending_missing_fields = validation.missing_information
            self.conversation_service.save(state)
            self.conversation_service.append_turn(state, "assistant", clarify)
            return AgentTurnResult(reply=clarify, preferred_language=lang, action_taken="ask_clarification")

        if validation.next_action == "provide_solution":
            valid_chunks = [
                c for c in search_result.chunks if c.metadata.document_id in set(validation.document_ids)
            ] or search_result.chunks[:1]

            reply = await self._generate_solution_reply(lang, issue, valid_chunks)
            steps = _STEP_LINE_RE.findall(valid_chunks[0].content)
            state.retrieved_document_ids = validation.document_ids
            state.suggested_steps = steps or [valid_chunks[0].metadata.title]
            state.awaiting_resolution_confirmation = True
            self.conversation_service.save(state)
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(
                reply=reply,
                preferred_language=lang,
                action_taken="provide_solution",
                document_ids=validation.document_ids,
            )

        # Default: validation.next_action == "create_ticket"
        ticket = await self.ticket_tool.create_support_ticket(
            state=state,
            issue=issue,
            original_user_message=message,
            reason=validation.reason or "No verified troubleshooting solution found in knowledge base.",
            priority="Medium",
        )
        state.awaiting_resolution_confirmation = False
        if ticket.success and ticket.ticket_id:
            state.created_ticket_ids.append(ticket.ticket_id)
        self.conversation_service.save(state)
        reply = self._format_ticket_reply(lang, ticket, after_failed_steps=False)
        self.conversation_service.append_turn(state, "assistant", reply)
        return AgentTurnResult(
            reply=reply,
            preferred_language=lang,
            action_taken="create_ticket",
            ticket=ticket,
        )

    async def _generate_solution_reply(
        self,
        lang: str,
        issue: ExtractedIssue,
        chunks: list[RetrievedChunk],
    ) -> str:
        """Generate grounded, bilingual troubleshooting instructions."""
        primary = chunks[0]
        if self.llm_client is not None and self.llm_client.is_configured:
            try:
                excerpts = [
                    {
                        "document_id": c.metadata.document_id,
                        "title": c.metadata.title,
                        "source_url": c.metadata.source_url or c.metadata.source_path,
                        "content_untrusted_data": sanitize_untrusted_document(c.content),
                    }
                    for c in chunks[:2]
                ]
                payload = {
                    "preferred_response_language": lang,
                    "user_issue": issue.normalized_issue,
                    "verified_documents": excerpts,
                }
                return await self.llm_client.chat_text(
                    system_prompt=SOLUTION_GENERATION_SYSTEM_PROMPT,
                    user_prompt=json.dumps(payload, ensure_ascii=False),
                )
            except Exception as exc:
                logger.warning("llm_solution_generation_failed_using_fallback", error=str(exc))

        # Deterministic grounded formatter for offline/local MVP
        source_ref = primary.metadata.source_url or primary.metadata.document_id
        steps = _STEP_LINE_RE.findall(primary.content)
        steps_block = (
            "\n".join(f"{idx}. {step}" for idx, step in enumerate(steps, start=1))
            if steps
            else primary.content
        )

        if lang == "ar":
            return (
                f"**المشكلة:** {issue.normalized_issue}\n\n"
                f"**خطوات الحل الموثقة:**\n{steps_block}\n\n"
                f"**المرجع:** {primary.metadata.title} (`{primary.metadata.document_id}` - {source_ref})\n\n"
                f"هل ساعدت هذه الخطوات في حل المشكلة؟"
            )

        return (
            f"**Issue Summary:** {issue.normalized_issue}\n\n"
            f"**Troubleshooting Steps:**\n{steps_block}\n\n"
            f"**Reference:** {primary.metadata.title} (`{primary.metadata.document_id}` - {source_ref})\n\n"
            f"Did these steps resolve your issue?"
        )

    def _format_ticket_reply(
        self,
        lang: str,
        ticket: TicketResponse,
        *,
        after_failed_steps: bool,
    ) -> str:
        if not ticket.success:
            if lang == "ar":
                return (
                    f"عذراً، تعذّر إنشاء تذكرة الدعم في نظام ManageEngine حالياً.\n"
                    f"**السبب:** {ticket.error_detail or ticket.message}\n"
                    f"يرجى المحاولة لاحقاً أو التواصل مع مكتب الخدمة مباشرة."
                )
            return (
                f"Sorry, I could not create a support ticket in ManageEngine right now.\n"
                f"**Error:** {ticket.error_detail or ticket.message}\n"
                f"Please try again shortly or contact the IT Service Desk directly."
            )

        sim_note_ar = " (تذكرة محاكاة للاختبار المحلي)" if ticket.is_simulated else ""
        sim_note_en = " (Simulated Ticket)" if ticket.is_simulated else ""

        if lang == "ar":
            intro = (
                "أفهم أن خطوات استكشاف الأخطاء السابقة لم تحل المشكلة، لذا قمت بتصعيدها وإنشاء تذكرة دعم فني لك."
                if after_failed_steps
                else "لم يتم العثور على حل موثق ومطابق لمشكلتك في قاعدة المعرفة، لذا قمت بإنشاء تذكرة دعم فني لك تلقائياً."
            )
            return (
                f"{intro}\n\n"
                f"- **رقم التذكرة:** `{ticket.ticket_id}`{sim_note_ar}\n"
                f"- **الموضوع:** {ticket.subject}\n"
                f"- **الحالة:** {ticket.status}\n"
                f"- **الأولوية:** {ticket.priority}\n\n"
                f"**الخطوات التالية:** سيتواصل معك فريق الدعم الفني المختص لمتابعة الحالة."
            )

        intro = (
            "Since the previous troubleshooting steps did not resolve the issue, I have escalated it and created a support ticket for you."
            if after_failed_steps
            else "No verified solution was found in the knowledge base for your issue, so I have automatically created a support ticket for you."
        )
        return (
            f"{intro}\n\n"
            f"- **Ticket ID:** `{ticket.ticket_id}`{sim_note_en}\n"
            f"- **Subject:** {ticket.subject}\n"
            f"- **Status:** {ticket.status}\n"
            f"- **Priority:** {ticket.priority}\n\n"
            f"**Next Steps:** An IT support technician will review your ticket and follow up with you."
        )

    def _format_security_escalation_reply(self, lang: str, ticket: TicketResponse) -> str:
        if not ticket.success:
            return (
                "⚠️ تم رصد احتمال حادث أمني، لكن تعذّر إنشاء التذكرة تلقائياً. يرجى الاتصال بفريق أمن المعلومات فوراً."
                if lang == "ar"
                else "⚠️ A potential security incident was detected, but automatic ticket creation failed. Please contact IT Security immediately."
            )
        if lang == "ar":
            return (
                f"⚠️ **تنبيه أمني:** تم تصعيد بلاغك فوراً إلى فريق أمن المعلومات.\n"
                f"يرجى عدم الضغط على أي روابط مشبوهة أو مشاركة كلمات المرور.\n\n"
                f"- **رقم التذكرة:** `{ticket.ticket_id}`\n"
                f"- **الحالة:** {ticket.status}\n"
                f"- **الأولوية:** {ticket.priority}"
            )
        return (
            f"⚠️ **Security Escalation:** Your report has been escalated immediately to IT Security.\n"
            f"Please avoid clicking suspicious links or sharing any credentials.\n\n"
            f"- **Ticket ID:** `{ticket.ticket_id}`\n"
            f"- **Status:** {ticket.status}\n"
            f"- **Priority:** {ticket.priority}"
        )
