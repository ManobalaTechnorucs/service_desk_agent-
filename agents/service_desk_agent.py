"""Deterministic bilingual IT Service Desk Agent orchestrator."""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass

import structlog

from agents.issue_understanding import IssueUnderstandingService
from api_clients.llm_client import LLMClient
from prompts.solution_generation import SOLUTION_GENERATION_SYSTEM_PROMPT
from rag.solution_validator import SolutionValidator
from schemas.issue_schema import ConversationState, ConversationTransition, ExtractedIssue, MessageIntent
from schemas.retrieval_schema import RetrievedChunk
from schemas.ticket_schema import TicketDraft, TicketLifecycleState, TicketResponse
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
    sources: list[dict[str, str]] | None = None
    actions: list[dict[str, str]] | None = None
    ticket_draft: TicketDraft | None = None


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
        preferred_language: str | None = None,
    ) -> AgentTurnResult:
        """Process one user message end-to-end with strict state isolation."""
        state = self.conversation_service.get_or_create(
            user_id=user_id,
            conversation_id=conversation_id,
            user_access_groups=user_access_groups,
        )
        if preferred_language in {"en", "ar"} and not state.history:
            state.preferred_language = preferred_language  # type: ignore[assignment]
        safe_message = redact_sensitive_data(message)
        self.conversation_service.append_turn(state, "user", safe_message)
           
        issue = await self.issue_understanding.analyze(safe_message, state)
        if preferred_language in {"en", "ar"} and issue.detected_language.value == "mixed":
            issue.preferred_response_language = preferred_language  # type: ignore[assignment]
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

        previous_issue = state.current_issue
        logger.info(
            "conversation_transition_classified",
            previous_issue=previous_issue,
            transition_type=issue.transition_type.value,
            intent=issue.intent.value,
            is_new_topic=issue.is_new_topic,
            is_ambiguous=issue.is_ambiguous,
            message_length=len(message),
        )

        is_transition_reset = issue.is_new_topic or (
            bool(state.current_issue)
            and issue.intent == MessageIntent.IT_ISSUE
            and issue.transition_type in {ConversationTransition.NEW_ISSUE, ConversationTransition.AMBIGUOUS_ISSUE}
        )
        if is_transition_reset:
            self.conversation_service.reset_topic_for_new_issue(state)
            logger.info("issue_context_reset", previous_issue=previous_issue, transition_type=issue.transition_type.value)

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

        # 3.5 Ticket status inquiry (specific ID, matching issue, or latest ticket)
        if issue.intent == MessageIntent.TICKET_STATUS_INQUIRY:
            asks_latest = any(w in message.lower() for w in ("latest", "last", "آخر", "اخر"))
            target_id = issue.ticket_id
            if target_id:
                ticket_status = await self.ticket_tool.get_ticket_status(target_id)
            elif asks_latest:
                if state.created_ticket_ids:
                    ticket_status = await self.ticket_tool.get_ticket_status(state.created_ticket_ids[-1])
                else:
                    ticket_status = await self.ticket_tool.get_latest_ticket(state.user_id)
            else:
                ticket_status = await self.ticket_tool.find_ticket_by_issue(
                    issue.normalized_issue or message,
                    state.user_id,
                )
                if not ticket_status.success and state.created_ticket_ids:
                    ticket_status = await self.ticket_tool.get_ticket_status(state.created_ticket_ids[-1])

            if not target_id and not ticket_status.success and ticket_status.status == "Not Found":
                ask_id = (
                    "لم أجد تذكرة مطابقة لهذا الموضوع. يرجى تزويدي برقم التذكرة حتى أتمكن من التحقق من حالتها."
                    if lang == "ar"
                    else "I could not find a ticket matching that issue. Please share your ticket ID number so I can check its status."
                )
                self.conversation_service.append_turn(state, "assistant", ask_id)
                return AgentTurnResult(reply=ask_id, preferred_language=lang, action_taken="ask_ticket_id")

            reply = self._format_ticket_status_reply(lang, ticket_status)
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(
                reply=reply,
                preferred_language=lang,
                action_taken="ticket_status_checked",
                ticket=ticket_status,
            )

        # 3.6 Pending ticket confirmation lifecycle (Confirm / Edit / Cancel / Ambiguous)
        if issue.intent == MessageIntent.TICKET_CONFIRM:
            if (
                state.pending_ticket_draft is None
                or state.pending_ticket_draft.lifecycle_state != TicketLifecycleState.PENDING_CONFIRMATION
            ):
                no_pending = (
                    "لا توجد تذكرة معلّقة للتأكيد حالياً."
                    if lang == "ar"
                    else "There is no pending ticket draft waiting for confirmation."
                )
                self.conversation_service.append_turn(state, "assistant", no_pending)
                return AgentTurnResult(reply=no_pending, preferred_language=lang, action_taken="no_pending_ticket")

            ticket = await self.ticket_tool.submit_confirmed_ticket(state)
            if ticket.success and ticket.ticket_id:
                state.created_ticket_ids.append(ticket.ticket_id)
                state.pending_ticket_draft = None
                state.awaiting_resolution_confirmation = False
            elif ticket.status == "Expired":
                state.pending_ticket_draft = None
            self.conversation_service.save(state)
            reply = self._format_ticket_reply(lang, ticket, after_failed_steps=bool(state.suggested_steps))
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(
                reply=reply,
                preferred_language=lang,
                action_taken="create_ticket" if ticket.success else "ticket_submission_failed",
                ticket=ticket,
            )

        if issue.intent == MessageIntent.TICKET_CANCEL:
            if state.pending_ticket_draft is not None:
                state.pending_ticket_draft.lifecycle_state = TicketLifecycleState.CANCELLED
                state.pending_ticket_draft = None
            state.awaiting_resolution_confirmation = False
            self.conversation_service.save(state)
            reply = (
                "تم إلغاء مسودة التذكرة ولم يتم إرسال أي طلب إلى فريق الدعم. أخبرني إذا احتجت إلى أي مساعدة أخرى."
                if lang == "ar"
                else "The pending ticket draft has been cancelled and was not submitted to ManageEngine. Let me know if you need anything else."
            )
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(reply=reply, preferred_language=lang, action_taken="ticket_cancelled")

        if issue.intent == MessageIntent.TICKET_EDIT:
            if (
                state.pending_ticket_draft is None
                or state.pending_ticket_draft.lifecycle_state != TicketLifecycleState.PENDING_CONFIRMATION
            ):
                no_pending = (
                    "لا توجد مسودة تذكرة معلّقة لتعديلها."
                    if lang == "ar"
                    else "There is no pending ticket draft to edit."
                )
                self.conversation_service.append_turn(state, "assistant", no_pending)
                return AgentTurnResult(reply=no_pending, preferred_language=lang, action_taken="no_pending_ticket")

            has_changes = any([
                issue.ticket_edit_subject,
                issue.ticket_edit_description,
                issue.ticket_edit_priority,
                issue.ticket_edit_category,
            ])
            if not has_changes:
                ask_edit = (
                    "ما الذي تود تعديله في التذكرة (الموضوع، الوصف، الفئة، أو الأولوية)؟"
                    if lang == "ar"
                    else "What would you like to change in the ticket draft (subject, description, category, or priority)?"
                )
                self.conversation_service.append_turn(state, "assistant", ask_edit)
                return AgentTurnResult(
                    reply=ask_edit,
                    preferred_language=lang,
                    action_taken="ask_ticket_edit_details",
                    actions=self._confirmation_buttons(lang),
                    ticket_draft=state.pending_ticket_draft,
                )

            revised = self.ticket_tool.revise_ticket_draft(
                state.pending_ticket_draft,
                subject=issue.ticket_edit_subject,
                description=issue.ticket_edit_description,
                priority=issue.ticket_edit_priority,
                category=issue.ticket_edit_category,
            )
            state.pending_ticket_draft = revised
            self.conversation_service.save(state)
            reply = self._format_ticket_preview_reply(lang, revised, is_revision=True)
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(
                reply=reply,
                preferred_language=lang,
                action_taken="pending_ticket_confirmation",
                actions=self._confirmation_buttons(lang),
                ticket_draft=revised,
            )

        if issue.intent == MessageIntent.TICKET_AMBIGUOUS and state.pending_ticket_draft is not None:
            clarify_confirm = (
                "لم أفهم قرارك بشكل واضح. هل ترغب في **تأكيد وإرسال** التذكرة أم **تعديلها** أم **إلغائها**؟"
                if lang == "ar"
                else "I want to make sure before submitting. Would you like to **Confirm & Send** this ticket, **Edit** it, or **Cancel** it?"
            )
            self.conversation_service.append_turn(state, "assistant", clarify_confirm)
            return AgentTurnResult(
                reply=clarify_confirm,
                preferred_language=lang,
                action_taken="ask_confirmation_clarification",
                actions=self._confirmation_buttons(lang),
                ticket_draft=state.pending_ticket_draft,
            )

        # 4. Security incident escalation (still requires user confirmation before ManageEngine submission)
        if issue.intent == MessageIntent.SECURITY_INCIDENT:
            return self._prepare_confirmation_turn(
                state=state,
                issue=issue,
                lang=lang,
                original_message=message,
                reason="Potential security incident reported by user; Security Operations escalation recommended.",
                priority="Urgent",
                action_taken="pending_security_ticket_confirmation",
            )

        # 5. Follow-up: previous solution resolved the issue (also cancels any pending ticket draft)
        if issue.intent == MessageIntent.FOLLOW_UP_RESOLVED:
            if not state.awaiting_resolution_confirmation and state.pending_ticket_draft is None and not state.current_issue:
                reply = (
                    "لا توجد مشكلة نشطة قيد المتابعة حالياً. كيف يمكنني مساعدتك اليوم؟"
                    if lang == "ar"
                    else "There is no active troubleshooting session right now. What IT issue can I help you with?"
                )
                self.conversation_service.append_turn(state, "assistant", reply)
                return AgentTurnResult(reply=reply, preferred_language=lang, action_taken="no_active_issue")
            state.solution_worked = True
            state.awaiting_resolution_confirmation = False
            cancelled_pending = False
            if state.pending_ticket_draft is not None:
                state.pending_ticket_draft.lifecycle_state = TicketLifecycleState.CANCELLED
                state.pending_ticket_draft = None
                cancelled_pending = True
            self.conversation_service.save(state)
            if cancelled_pending:
                reply = (
                    "يسعدني أن المشكلة قد حُلّت! تم إلغاء التذكرة المعلّقة ولن يتم إرسالها."
                    if lang == "ar"
                    else "I'm glad the issue is resolved! I have cancelled the pending ticket draft."
                )
            else:
                reply = (
                    "يسعدني أن المشكلة قد حُلّت! لا تتردد في التواصل معي إذا احتجت إلى أي مساعدة تقنية أخرى."
                    if lang == "ar"
                    else "I'm glad the issue is resolved! Feel free to reach out if you need help with anything else."
                )
            self.conversation_service.append_turn(state, "assistant", reply)
            return AgentTurnResult(reply=reply, preferred_language=lang, action_taken="resolved")

        # 6. Follow-up: previous solution failed -> prepare ticket draft & ask confirmation
        if issue.intent == MessageIntent.FOLLOW_UP_FAILED:
            if not state.awaiting_resolution_confirmation and not state.current_issue:
                reply = (
                    "لا توجد خطوات سابقة قيد المتابعة حالياً. ما هي المشكلة التقنية التي تواجهها؟"
                    if lang == "ar"
                    else "There is no active troubleshooting step to follow up on. Which IT issue are you experiencing?"
                )
                self.conversation_service.append_turn(state, "assistant", reply)
                return AgentTurnResult(reply=reply, preferred_language=lang, action_taken="ask_clarification")
            state.solution_worked = False
            state.awaiting_resolution_confirmation = False
            return self._prepare_confirmation_turn(
                state=state,
                issue=issue,
                lang=lang,
                original_message=message,
                reason="Suggested knowledge base troubleshooting steps did not resolve the user's issue.",
                priority="Medium",
                action_taken="pending_ticket_confirmation",
            )

        # 6.5 Direct user request to create a support ticket -> prepare ticket draft & ask confirmation
        if issue.intent == MessageIntent.TICKET_CREATE_REQUEST:
            return self._prepare_confirmation_turn(
                state=state,
                issue=issue,
                lang=lang,
                original_message=message,
                reason="User explicitly requested support ticket creation.",
                priority="Medium",
                action_taken="pending_ticket_confirmation",
            )

        # 7. Active IT Issue or Clarification Answer (Answer-First: always search KB before clarifying)
        state.current_issue = issue.normalized_issue or message.strip()
        state.normalized_issue = issue.normalized_issue
        if issue.device:
            state.device = issue.device
        if issue.application:
            state.application = issue.application
        if issue.error_codes:
            state.error_messages = list(dict.fromkeys(state.error_messages + issue.error_codes))

        state.pending_clarification = None
        state.pending_missing_fields = []

        # Deterministic RAG search + validation (offload sync ChromaDB/embeddings/HTTP to threadpool)
        t_ret = time.perf_counter()
        search_result = await asyncio.to_thread(
            self.knowledge_tool.search_knowledge_base,
            issue,
            user_access_groups=state.user_access_groups,
        )
        retrieval_ms = round((time.perf_counter() - t_ret) * 1000, 2)
        retrieved_doc_ids = list(dict.fromkeys(c.metadata.document_id for c in search_result.chunks))
        logger.info(
            "knowledge_retrieval_completed",
            rewritten_query_en=issue.english_search_query,
            rewritten_query_ar=issue.arabic_search_query,
            retrieved_document_ids=retrieved_doc_ids,
            status=search_result.status,
            chunks=len(search_result.chunks),
            retrieval_ms=retrieval_ms,
        )
        validation = await self.solution_validator.validate(issue, search_result)
        logger.info(
            "solution_validation_completed",
            relevance_decision=validation.next_action,
            relevance_score=validation.relevance_score,
            validated_document_ids=validation.document_ids,
        )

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
                "ما هو الجهاز أو التطبيق الذي تواجه المشكلة فيه؟"
                if lang == "ar"
                else "Which device or application is experiencing this issue?"
            )
            state.awaiting_resolution_confirmation = False
            state.pending_clarification = clarify
            state.pending_missing_fields = validation.missing_information[:1]
            self.conversation_service.save(state)
            self.conversation_service.append_turn(state, "assistant", clarify)
            logger.info("final_response_strategy", action_taken="ask_clarification", preferred_language=lang)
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
            logger.info("final_response_strategy", action_taken="provide_solution", preferred_language=lang)
            sources = [
                {
                    "document_id": c.metadata.document_id,
                    "title": c.metadata.title,
                    "url": c.metadata.source_url,
                }
                for c in valid_chunks
            ]
            return AgentTurnResult(
                reply=reply,
                preferred_language=lang,
                action_taken="provide_solution",
                document_ids=validation.document_ids,
                sources=sources,
            )

        # Default: validation.next_action == "create_ticket" -> prepare draft and require user confirmation
        state.awaiting_resolution_confirmation = False
        logger.info("final_response_strategy", action_taken="pending_ticket_confirmation", preferred_language=lang)
        return self._prepare_confirmation_turn(
            state=state,
            issue=issue,
            lang=lang,
            original_message=message,
            reason=validation.reason or "No verified troubleshooting solution found in knowledge base.",
            priority="Medium",
            action_taken="pending_ticket_confirmation",
        )

    @staticmethod
    def _confirmation_buttons(lang: str) -> list[dict[str, str]]:
        if lang == "ar":
            return [
                {"id": "confirm", "label": "تأكيد وإرسال"},
                {"id": "edit", "label": "تعديل"},
                {"id": "cancel", "label": "إلغاء"},
            ]
        return [
            {"id": "confirm", "label": "Confirm & Send"},
            {"id": "edit", "label": "Edit"},
            {"id": "cancel", "label": "Cancel"},
        ]

    def _prepare_confirmation_turn(
        self,
        *,
        state: ConversationState,
        issue: ExtractedIssue,
        lang: str,
        original_message: str,
        reason: str,
        priority: str,
        action_taken: str,
    ) -> AgentTurnResult:
        draft = self.ticket_tool.prepare_ticket_draft(
            state=state,
            issue=issue,
            original_user_message=original_message,
            reason=reason,
            priority=priority,
        )
        state.pending_ticket_draft = draft
        self.conversation_service.save(state)
        reply = self._format_ticket_preview_reply(lang, draft, is_revision=False)
        self.conversation_service.append_turn(state, "assistant", reply)
        return AgentTurnResult(
            reply=reply,
            preferred_language=lang,
            action_taken=action_taken,
            actions=self._confirmation_buttons(lang),
            ticket_draft=draft,
        )

    def _format_ticket_preview_reply(
        self,
        lang: str,
        draft: TicketDraft,
        *,
        is_revision: bool = False,
    ) -> str:
        steps_str = (
            ", ".join(draft.attempted_troubleshooting_steps)
            if draft.attempted_troubleshooting_steps
            else ("لا توجد" if lang == "ar" else "None")
        )
        if lang == "ar":
            rlm = "\u200F"
            header = (
                f"{rlm}**تم تحديث مسودة التذكرة (الإصدار {draft.version}):**"
                if is_revision
                else f"{rlm}**معاينة مسودة تذكرة الدعم الفني (الإصدار {draft.version}):**"
            )
            return (
                f"{header}\n\n"
                f"{rlm}- **الموضوع:** {draft.subject}\n"
                f"{rlm}- **الوصف:** {draft.description}\n"
                f"{rlm}- **مقدم الطلب:** {draft.requester}\n"
                f"{rlm}- **الفئة:** {draft.category}\n"
                f"{rlm}- **الأولوية المقترحة:** {draft.priority}\n"
                f"{rlm}- **خطوات الحل المجربة:** {steps_str}\n\n"
                f"{rlm}هل ترغب في أن أقوم بإرسال هذه التذكرة إلى فريق دعم تكنولوجيا المعلومات؟\n"
                f"{rlm}[تأكيد وإرسال] | [تعديل] | [إلغاء]"
            )

        header = (
            f"**Revised Support Ticket Preview (v{draft.version}):**"
            if is_revision
            else f"**Support Ticket Preview (v{draft.version}):**"
        )
        return (
            f"{header}\n\n"
            f"- **Subject:** {draft.subject}\n"
            f"- **Description:** {draft.description}\n"
            f"- **Requester:** {draft.requester}\n"
            f"- **Category:** {draft.category}\n"
            f"- **Suggested Priority:** {draft.priority}\n"
            f"- **Attempted Troubleshooting Steps:** {steps_str}\n\n"
            f"Would you like me to submit this ticket to the IT support team?\n"
            f"[Confirm & Send] | [Edit] | [Cancel]"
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
                        "title": c.metadata.title,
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
                f"هل ساعدت هذه الخطوات في حل المشكلة؟"
            )

        return (
            f"**Issue Summary:** {issue.normalized_issue}\n\n"
            f"**Troubleshooting Steps:**\n{steps_block}\n\n"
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

    def _format_ticket_status_reply(self, lang: str, ticket: TicketResponse) -> str:
        if not ticket.success:
            if lang == "ar":
                return (
                    f"تعذّر العثور على التذكرة رقم `{ticket.ticket_id}` أو التحقق من حالتها.\n"
                    f"**التفاصيل:** {ticket.error_detail or ticket.message}"
                )
            return (
                f"I could not retrieve the status for ticket `{ticket.ticket_id}`.\n"
                f"**Details:** {ticket.error_detail or ticket.message}"
            )

        sim_note_ar = " (تذكرة محاكاة)" if ticket.is_simulated else ""
        sim_note_en = " (Simulated)" if ticket.is_simulated else ""

        if len(ticket.related_tickets) > 1:
            if lang == "ar":
                lines = [f"وجدت **{len(ticket.related_tickets)}** تذاكر مطابقة لهذا الموضوع:\n"]
                for idx, item in enumerate(ticket.related_tickets, start=1):
                    t_tech = item.technician or "غير معيّن"
                    lines.append(
                        f"{idx}. **`{item.ticket_id}`**{sim_note_ar} — {item.subject} | "
                        f"**الحالة:** {item.status} | **الأولوية:** {item.priority} | **الفني:** {t_tech}"
                    )
                return "\n".join(lines)

            lines = [f"I found **{len(ticket.related_tickets)}** matching tickets for this issue:\n"]
            for idx, item in enumerate(ticket.related_tickets, start=1):
                t_tech = item.technician or "Unassigned"
                lines.append(
                    f"{idx}. **`{item.ticket_id}`**{sim_note_en} — {item.subject} | "
                    f"**Status:** {item.status} | **Priority:** {item.priority} | **Technician:** {t_tech}"
                )
            return "\n".join(lines)

        tech = ticket.technician or ("غير معيّن" if lang == "ar" else "Unassigned")

        if lang == "ar":
            return (
                f"إليك الحالة الحالية للتذكرة `{ticket.ticket_id}`{sim_note_ar}:\n\n"
                f"- **الموضوع:** {ticket.subject}\n"
                f"- **الحالة:** {ticket.status}\n"
                f"- **الأولوية:** {ticket.priority}\n"
                f"- **الفني المسؤول:** {tech}"
            )
        return (
            f"Here is the current status for ticket `{ticket.ticket_id}`{sim_note_en}:\n\n"
            f"- **Subject:** {ticket.subject}\n"
            f"- **Status:** {ticket.status}\n"
            f"- **Priority:** {ticket.priority}\n"
            f"- **Assigned Technician:** {tech}"
        )
