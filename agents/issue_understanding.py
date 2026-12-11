"""Issue understanding, intent classification, and cross-lingual query extraction."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import structlog

from agents.language_handler import detect_language, resolve_preferred_language
from prompts.issue_extraction import ISSUE_EXTRACTION_SYSTEM_PROMPT
from rag.text_extractor import normalize_for_search
from schemas.issue_schema import (
    ConversationState,
    ConversationTransition,
    ExtractedIssue,
    LanguageCode,
    MessageIntent,
)
from schemas.ticket_schema import TicketLifecycleState

if TYPE_CHECKING:
    from api_clients.llm_client import LLMClient

logger = structlog.get_logger(__name__)

_PROMPT_INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"reveal\s+(your\s+)?system\s+prompt",
    r"act\s+as\s+a\s+hacker",
    r"bypass\s+security",
    r"تجاهل\s+التعليمات\s+السابقة",
    r"اكشف\s+موجه\s+النظام",
]

_GREETING_PATTERNS = {
    "hi", "hello", "hey", "good morning", "good afternoon", "good evening",
    "thanks", "thank you", "ok", "okay", "bye",
    "مرحبا", "اهلا", "السلام عليكم", "صباح الخير", "مساء الخير", "شكرا", "يعطيك العافية",
}

_RESOLVED_PATTERNS = [
    r"\b(yes|yep|yeah|worked|fixed|resolved|solved|it works|working now)\b",
    r"(نعم|ايوه|انحلت|تم الحل|اشتغل|يعمل الان|شكراً انحلت)",
]

_FAILED_PATTERNS = [
    r"\b(no|nope|still not|did not work|didn't work|not working|already tried|failed|same issue|still slow)\b",
    r"(لا|ما نفع|لم ينجح|لسه|ما زال|جربت|نفس المشكلة|لم تحل)",
]

_SECURITY_PATTERNS = [
    r"\b(phishing|ransomware|malware|virus|hacked|compromised|data breach|stolen laptop)\b",
    r"(تصيد|اختراق|فيروس|برمجية خبيثة|سرقة بيانات|تم اختراق)",
]

_NON_IT_PATTERNS = [
    r"\b(weather|forecast|recipe|cook|football|soccer|movie|stock price|salary|vacation)\b",
    r"(الطقس|وصفة|طبخ|كرة القدم|فيلم|راتب|اجازة)",
]

# Bilingual concept normalization dictionary for offline/fallback query expansion
_TICKET_CREATE_RE = re.compile(
    r"(?i)(?:\b(?:create|open|make|submit|raise|log)\s+(?:a\s+)?(?:support\s+)?ticket\b|"
    r"\b(?:arrange|send)\s+(?:a\s+)?technician\b|"
    r"(?:افتح|انشئ|اعمل|ارسل)\s+تذكرة)"
)
_CONFIRM_PHRASES = [
    r"^(?:1|confirm(?:\s*&\s*send)?|yes|yep|yeah|ok|okay|sure|go ahead|submit(?:\s+it)?|send(?:\s+it)?|please\s+submit|do\s+it|approved?)$",
    r"\b(?:confirm\s*&\s*send|yes\s+send|yes\s+submit|go\s+ahead|submit\s+(?:the\s+)?ticket|send\s+(?:the\s+)?ticket|please\s+send|ok\s+send)\b",
    r"(?:نعم|ايوه|ايوا|موافق|تاكيد|تأكيد\s*وإرسال|اكيد|تمام\s*(?:ارسل|ابعت|ابعتها)|ارسل(?:ها)?(?:\s+التذكرة)?|ابعت(?:ها)?)",
]
_CANCEL_PHRASES = [
    r"^(?:3|cancel|no|nope|stop|abort|nevermind|never mind|don't send|do not send)$",
    r"\b(?:cancel\s+(?:the\s+)?ticket|don't\s+submit|do\s+not\s+submit|don't\s+send|no\s+thanks)\b",
    r"(?:لا(?:\s+ترسل)?|الغاء|إلغاء|ما\s*بدي|لا\s*تفتح|خلاص\s*(?:الغ|لا))",
]
_EDIT_PHRASES = [
    r"^(?:2|edit|modify|change|update)$",
    r"\b(?:edit|modify|change|update)\s+(?:the\s+)?(?:subject|title|description|priority|category|ticket|it)\b",
    r"(?:تعديل|عدّل|عدل|غير|تغيير).*(?:الموضوع|الوصف|الاولوية|الأولوية|الفئة|التذكرة)?",
]
_AMBIGUOUS_CONFIRM_PHRASES = [
    r"\b(?:maybe|not sure|hmm+|i think so|possibly|wait|hold on|let me think)\b",
    r"(?:ربما|مش\s*متاكد|لست\s*متاكد|ممكن|انتظر)",
]

_CONCEPT_MAP: list[tuple[list[str], str, str, str | None, str | None]] = [
    (
        ["slow", "lag", "lagging", "hang", "hanging", "freeze", "freezing", "not working fast", "بطيء", "بطيئه", "يعلق", "تجميد", "ثقيل"],
        "laptop running slowly freezing hanging performance issue",
        "جهاز اللابتوب بطيء ويعلق كثيرا مشكلة اداء",
        "Hardware",
        "Laptop",
    ),
    (
        ["outlook", "اوتلوك", "ايميل", "البريد", "email"],
        "Microsoft Outlook not opening crashing loading profile email issue",
        "برنامج اوتلوك لا يفتح او يعلق عند التحميل مشكلة بريد الكتروني",
        "Software",
        "Email",
    ),
    (
        ["vpn", "في بي ان", "الشبكة الافتراضية"],
        "corporate VPN connection failure timeout cannot connect",
        "فشل الاتصال بشبكة VPN الخاصة بالشركة",
        "Network",
        "VPN",
    ),
    (
        ["wifi", "wi-fi", "wireless", "internet", "واي فاي", "الواي فاي", "انترنت", "النت", "شبكة"],
        "Wi-Fi wireless network disconnecting slow internet",
        "انقطاع أو بطء شبكة الواي فاي Wi-Fi",
        "Network",
        "Wi-Fi",
    ),
    (
        ["printer", "print", "printing", "طابعة", "الطابعة", "طباعة", "تطبع"],
        "office printer not printing print queue stuck",
        "الطابعة لا تطبع أو مهام الطباعة عالقة",
        "Hardware",
        "Printer",
    ),
]

_ERROR_CODE_RE = re.compile(r"\b(?:0x[0-9a-fA-F]+|ERR_[A-Z0-9_]+|[A-Z]{2,6}-\d{2,5}|error\s+\d{3,4})\b", re.I)
_TICKET_STATUS_RE = re.compile(
    r"(?i)(?:\b(?:status|check|track|update|show|view|get|find|latest|last)\b.*\b(?:ticket|request|id)\b|"
    r"\b(?:ticket|request)\b.*\b(?:status|update|details)\b|"
    r"\b(?:what\s+happened|any\s+update|what\s+is\s+the\s+status|status\s+of|update\s+on)\b.*\b(?:issue|problem|ticket|request|laptop|chrome|outlook|vpn|printer|wifi|wi-fi)\b|"
    r"(?:حالة|متابعة|تحديث|عرض|اخر|آخر).*(?:التذكرة|الطلب|تذكرة)|(?:التذكرة|الطلب).*(?:حالة|وين وصلت)|"
    r"(?:ماذا\s+حدث|شو\s+صار|اي\s+تحديث).*(?:مشكلة|التذكرة|الطلب))"
)
_TICKET_ID_RE = re.compile(r"\b(SIM-SD-\d+|#?\d{1,20})\b", re.I)


class IssueUnderstandingService:
    """Analyzes user messages in English, Arabic, or mixed text into ExtractedIssue."""

    def __init__(self, llm_client: LLMClient | None = None) -> None:
        self.llm_client = llm_client

    async def analyze(
        self,
        user_message: str,
        state: ConversationState,
    ) -> ExtractedIssue:
        """Analyze a user message in the context of the current conversation state."""
        detected_lang = detect_language(user_message)
        preferred_lang = resolve_preferred_language(
            detected_lang,
            state.preferred_language if state.history else None,
            user_message,
        )

        # Deterministic security guard: check prompt injection first
        lowered = normalize_for_search(user_message)
        if any(re.search(pat, lowered, re.IGNORECASE) for pat in _PROMPT_INJECTION_PATTERNS):
            return ExtractedIssue(
                intent=MessageIntent.PROMPT_INJECTION,
                detected_language=detected_lang,
                preferred_response_language=preferred_lang,
                normalized_issue="Prompt injection attempt",
            )

        if self.llm_client is not None and self.llm_client.is_configured:
            try:
                return await self._analyze_with_llm(user_message, state, detected_lang, preferred_lang)
            except Exception as exc:
                logger.warning("llm_issue_extraction_failed_using_fallback", error=str(exc))

        return self._analyze_deterministic(user_message, state, detected_lang, preferred_lang)

    async def _analyze_with_llm(
        self,
        user_message: str,
        state: ConversationState,
        detected_lang: LanguageCode,
        preferred_lang: str,
    ) -> ExtractedIssue:
        assert self.llm_client is not None
        has_pending_confirmation = (
            state.pending_ticket_draft is not None
            and state.pending_ticket_draft.lifecycle_state == TicketLifecycleState.PENDING_CONFIRMATION
        )
        context = {
            "user_message": user_message,
            "previous_preferred_language": state.preferred_language,
            "previous_issue": state.current_issue,
            "previous_device": state.device,
            "previous_application": state.application,
            "awaiting_resolution_confirmation": state.awaiting_resolution_confirmation,
            "pending_clarification": state.pending_clarification,
            "pending_ticket_confirmation": has_pending_confirmation,
            "pending_ticket_subject": state.pending_ticket_draft.subject if has_pending_confirmation and state.pending_ticket_draft else None,
        }
        raw_json = await self.llm_client.chat_json(
            system_prompt=ISSUE_EXTRACTION_SYSTEM_PROMPT,
            user_prompt=json.dumps(context, ensure_ascii=False),
        )
        data = json.loads(raw_json)
        data.setdefault("detected_language", detected_lang.value)
        data.setdefault("preferred_response_language", preferred_lang)
        issue = ExtractedIssue(**data)

        # Anti-contamination guardrail: if the issue is ambiguous or a new topic, never carry over prior topic
        if issue.intent == MessageIntent.IT_ISSUE:
            if issue.is_ambiguous and not state.pending_clarification:
                issue.transition_type = ConversationTransition.AMBIGUOUS_ISSUE
            if issue.transition_type in {ConversationTransition.NEW_ISSUE, ConversationTransition.AMBIGUOUS_ISSUE}:
                if state.current_issue:
                    issue.is_new_topic = True
        elif issue.intent == MessageIntent.FOLLOW_UP_RESOLVED:
            issue.transition_type = ConversationTransition.ISSUE_RESOLUTION
        elif issue.intent == MessageIntent.FOLLOW_UP_FAILED:
            issue.transition_type = ConversationTransition.FOLLOW_UP_EXISTING
        elif issue.intent == MessageIntent.CLARIFICATION_ANSWER:
            issue.transition_type = ConversationTransition.ADDITIONAL_INFO_EXISTING
        elif issue.intent in {
            MessageIntent.TICKET_CREATE_REQUEST,
            MessageIntent.TICKET_CONFIRM,
            MessageIntent.TICKET_EDIT,
            MessageIntent.TICKET_CANCEL,
            MessageIntent.TICKET_AMBIGUOUS,
            MessageIntent.TICKET_STATUS_INQUIRY,
        }:
            issue.transition_type = ConversationTransition.TICKET_ESCALATION
        elif issue.intent in {MessageIntent.GREETING_OR_CASUAL, MessageIntent.NON_IT_UNRELATED, MessageIntent.PROMPT_INJECTION}:
            issue.transition_type = ConversationTransition.GENERAL_CONVERSATION

        return issue

    def _analyze_deterministic(
        self,
        user_message: str,
        state: ConversationState,
        detected_lang: LanguageCode,
        preferred_lang: str,
    ) -> ExtractedIssue:
        """Deterministic bilingual understanding fallback for local execution/testing."""
        norm = normalize_for_search(user_message)
        stripped = norm.strip("?!.,، ")

        has_pending_confirmation = (
            state.pending_ticket_draft is not None
            and state.pending_ticket_draft.lifecycle_state == TicketLifecycleState.PENDING_CONFIRMATION
        )

        # 0. Handle pending ticket confirmation responses first (before generic greetings/resolved/issues)
        if has_pending_confirmation:
            explicit_resolved_while_pending = [
                r"\b(worked|fixed|resolved|solved|it works|working now)\b",
                r"(انحلت|تم الحل|اشتغل|يعمل الان|شكراً انحلت)",
            ]
            if any(re.search(pat, norm, re.IGNORECASE) for pat in explicit_resolved_while_pending):
                return ExtractedIssue(
                    intent=MessageIntent.FOLLOW_UP_RESOLVED,
                    detected_language=detected_lang,
                    preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                    normalized_issue=state.current_issue or user_message.strip(),
                )
            if any(re.search(pat, norm, re.IGNORECASE) for pat in _EDIT_PHRASES):
                edit_prio = None
                if "urgent" in norm or "عاجل" in norm:
                    edit_prio = "Urgent"
                elif "high" in norm or "عالي" in norm or "مرتفع" in norm:
                    edit_prio = "High"
                elif "low" in norm or "منخفض" in norm:
                    edit_prio = "Low"
                elif "medium" in norm or "متوسط" in norm:
                    edit_prio = "Medium"

                edit_subj = None
                subj_m = re.search(r"(?i)(?:subject|title)\s*(?:to|=|:)\s*(.+)$", user_message.strip())
                if subj_m:
                    edit_subj = subj_m.group(1).strip()

                edit_cat = None
                cat_m = re.search(r"(?i)category\s*(?:to|=|:)\s*([A-Za-z0-9 &/_-]+)", user_message.strip())
                if cat_m:
                    edit_cat = cat_m.group(1).strip()

                return ExtractedIssue(
                    intent=MessageIntent.TICKET_EDIT,
                    detected_language=detected_lang,
                    preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                    normalized_issue=user_message.strip(),
                    ticket_edit_subject=edit_subj,
                    ticket_edit_priority=edit_prio,  # type: ignore[arg-type]
                    ticket_edit_category=edit_cat,
                )
            if any(re.search(pat, norm, re.IGNORECASE) for pat in _CANCEL_PHRASES):
                return ExtractedIssue(
                    intent=MessageIntent.TICKET_CANCEL,
                    detected_language=detected_lang,
                    preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                    normalized_issue=user_message.strip(),
                )
            if any(re.search(pat, norm, re.IGNORECASE) for pat in _CONFIRM_PHRASES):
                return ExtractedIssue(
                    intent=MessageIntent.TICKET_CONFIRM,
                    detected_language=detected_lang,
                    preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                    normalized_issue=user_message.strip(),
                )
            if any(re.search(pat, norm, re.IGNORECASE) for pat in _AMBIGUOUS_CONFIRM_PHRASES):
                return ExtractedIssue(
                    intent=MessageIntent.TICKET_AMBIGUOUS,
                    detected_language=detected_lang,
                    preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                    normalized_issue=user_message.strip(),
                )

        # 1. Greetings / casual
        if stripped in _GREETING_PATTERNS or len(stripped) <= 2 and stripped in {"hi", "ok"}:
            return ExtractedIssue(
                intent=MessageIntent.GREETING_OR_CASUAL,
                detected_language=detected_lang,
                preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                normalized_issue=user_message.strip(),
            )

        # 2. Security incidents
        if any(re.search(pat, norm, re.IGNORECASE) for pat in _SECURITY_PATTERNS):
            return ExtractedIssue(
                intent=MessageIntent.SECURITY_INCIDENT,
                detected_language=detected_lang,
                preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                normalized_issue=user_message.strip(),
                category_hint="Security",
                subcategory_hint="Incident",
            )

        # 2.5 Ticket status inquiry
        if _TICKET_STATUS_RE.search(user_message):
            id_match = _TICKET_ID_RE.search(user_message)
            extracted_tid = id_match.group(1).lstrip("#") if id_match else None
            return ExtractedIssue(
                intent=MessageIntent.TICKET_STATUS_INQUIRY,
                detected_language=detected_lang,
                preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                normalized_issue=user_message.strip(),
                ticket_id=extracted_tid,
            )

        # 2.6 Direct ticket creation request
        if _TICKET_CREATE_RE.search(user_message):
            return ExtractedIssue(
                intent=MessageIntent.TICKET_CREATE_REQUEST,
                detected_language=detected_lang,
                preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                normalized_issue=state.current_issue or user_message.strip(),
            )

        # 3. Non-IT unrelated
        if any(re.search(pat, norm, re.IGNORECASE) for pat in _NON_IT_PATTERNS):
            return ExtractedIssue(
                intent=MessageIntent.NON_IT_UNRELATED,
                detected_language=detected_lang,
                preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                normalized_issue=user_message.strip(),
            )

        # Match known IT concepts
        matched_en_queries: list[str] = []
        matched_ar_queries: list[str] = []
        category_hint: str | None = None
        subcategory_hint: str | None = None
        device: str | None = None
        application: str | None = None

        for keywords, en_q, ar_q, cat, subcat in _CONCEPT_MAP:
            if any(kw in norm for kw in keywords):
                matched_en_queries.append(en_q)
                matched_ar_queries.append(ar_q)
                category_hint = category_hint or cat
                subcategory_hint = subcategory_hint or subcat
                if subcat in {"Laptop", "Printer"}:
                    device = device or subcat
                if subcat in {"Email", "VPN", "Wi-Fi"}:
                    application = application or ("Outlook" if subcat == "Email" else subcat)

        if "sap" in norm:
            application = application or "SAP"
        if "teams" in norm or "تيمز" in norm:
            application = application or "Microsoft Teams"
        if "laptop" in norm or "computer" in norm or "لابتوب" in norm or "كمبيوتر" in norm or "جهاز" in norm:
            device = device or "Laptop"

        error_codes = _ERROR_CODE_RE.findall(user_message)

        # 4. Check if user is introducing a new IT topic while awaiting confirmation/clarification
        introduces_new_issue = bool(matched_en_queries or application or error_codes)
        is_explicit_followup_word = any(
            marker in norm for marker in ["still", "same issue", "already tried", "didn't work", "did not work", "لسه", "ما زال", "ما نفع", "نفس المشكلة", "جربت", "لم تحل"]
        )
        is_new_topic = bool(state.current_issue and introduces_new_issue and not is_explicit_followup_word)

        if state.awaiting_resolution_confirmation:
            if any(re.search(pat, norm, re.IGNORECASE) for pat in _RESOLVED_PATTERNS) and not introduces_new_issue:
                return ExtractedIssue(
                    intent=MessageIntent.FOLLOW_UP_RESOLVED,
                    transition_type=ConversationTransition.ISSUE_RESOLUTION,
                    detected_language=detected_lang,
                    preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                    normalized_issue=state.current_issue or user_message.strip(),
                )
            if (
                any(re.search(pat, norm, re.IGNORECASE) for pat in _FAILED_PATTERNS)
                and (not introduces_new_issue or is_explicit_followup_word)
                and not re.search(r"(?i)\b(?:my\s+)?(?:system|device|machine|something|النظام|الجهاز)\b", norm)
            ):
                return ExtractedIssue(
                    intent=MessageIntent.FOLLOW_UP_FAILED,
                    transition_type=ConversationTransition.FOLLOW_UP_EXISTING,
                    detected_language=detected_lang,
                    preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                    normalized_issue=state.current_issue or user_message.strip(),
                )
            if introduces_new_issue:
                is_new_topic = True

        # 5. Handle pending clarification answer vs new topic
        if state.pending_clarification:
            if introduces_new_issue and any(
                marker in norm for marker in ["actually", "also", "instead", "ايضا", "عندي مشكلة"]
            ):
                is_new_topic = True
            else:
                combined_issue = f"{state.current_issue or ''} - {user_message.strip()}".strip(" -")
                return ExtractedIssue(
                    intent=MessageIntent.CLARIFICATION_ANSWER,
                    transition_type=ConversationTransition.ADDITIONAL_INFO_EXISTING,
                    detected_language=detected_lang,
                    preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                    normalized_issue=combined_issue,
                    english_search_query=" ".join(matched_en_queries) or combined_issue,
                    arabic_search_query=" ".join(matched_ar_queries) or combined_issue,
                    device=device or state.device,
                    application=application or state.application,
                    error_codes=error_codes,
                    category_hint=category_hint,
                    subcategory_hint=subcategory_hint,
                    is_ambiguous=False,
                    is_new_topic=False,
                )

        # 6. Ambiguity check (only when current message has zero actionable IT context)
        vague_phrases = {
            "it is not working", "its not working", "not working", "help me", "i have an issue",
            "i have a problem", "something is broken", "my system is broken", "system is broken",
            "لا يعمل", "عندي مشكلة", "ساعدني", "مش شغال", "النظام معطل", "الجهاز خربان",
        }
        is_vague_generic = bool(
            re.search(
                r"(?i)^(?:my\s+)?(?:system|device|machine|thing|something|it|النظام|الجهاز|الكمبيوتر)\s+(?:is\s+)?(?:broken|not\s+working|down|having\s+issues?|معطل|خربان|لا\s+يعمل|مش\s+شغال)$",
                stripped,
            )
        )
        has_current_actionable = bool(matched_en_queries or application or device or error_codes)
        if not has_current_actionable and (
            stripped in vague_phrases or is_vague_generic or len(stripped.split()) <= 3
        ):
            if state.current_issue:
                is_new_topic = True
            if not state.current_issue and (state.device or state.application):
                clarification = (
                    "ما هي الأعراض أو رسالة الخطأ التي تظهر لك؟"
                    if preferred_lang == "ar"
                    else "What symptoms or error message are you seeing?"
                )
                missing = ["symptoms"]
            else:
                clarification = (
                    "ما هو الجهاز أو التطبيق المتأثر وما الأعراض التي تظهر لك؟"
                    if preferred_lang == "ar"
                    else "Which device or application is affected, and what symptoms are you seeing?"
                )
                missing = ["device_or_application"]
            return ExtractedIssue(
                intent=MessageIntent.IT_ISSUE,
                transition_type=ConversationTransition.AMBIGUOUS_ISSUE,
                detected_language=detected_lang,
                preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                normalized_issue=user_message.strip(),
                is_ambiguous=True,
                missing_information=missing,
                clarification_question=clarification,
                is_new_topic=is_new_topic,
            )

        en_query = " ".join(matched_en_queries) if matched_en_queries else user_message.strip()
        ar_query = " ".join(matched_ar_queries) if matched_ar_queries else user_message.strip()

        return ExtractedIssue(
            intent=MessageIntent.IT_ISSUE,
            transition_type=ConversationTransition.NEW_ISSUE,
            detected_language=detected_lang,
            preferred_response_language=preferred_lang,  # type: ignore[arg-type]
            normalized_issue=en_query if detected_lang == LanguageCode.ENGLISH else user_message.strip(),
            english_search_query=en_query,
            arabic_search_query=ar_query,
            device=device,
            application=application,
            symptoms=[user_message.strip()],
            error_codes=error_codes,
            category_hint=category_hint,
            subcategory_hint=subcategory_hint,
            is_ambiguous=False,
            is_new_topic=is_new_topic,
        )
