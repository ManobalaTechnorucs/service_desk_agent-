"""Issue understanding, intent classification, and cross-lingual query extraction."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import structlog

from agents.language_handler import detect_language, resolve_preferred_language
from prompts.issue_extraction import ISSUE_EXTRACTION_SYSTEM_PROMPT
from rag.text_extractor import normalize_for_search
from schemas.issue_schema import ConversationState, ExtractedIssue, LanguageCode, MessageIntent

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
        context = {
            "user_message": user_message,
            "previous_preferred_language": state.preferred_language,
            "current_issue": state.current_issue,
            "awaiting_resolution_confirmation": state.awaiting_resolution_confirmation,
            "pending_clarification": state.pending_clarification,
        }
        raw_json = await self.llm_client.chat_json(
            system_prompt=ISSUE_EXTRACTION_SYSTEM_PROMPT,
            user_prompt=json.dumps(context, ensure_ascii=False),
        )
        data = json.loads(raw_json)
        data.setdefault("detected_language", detected_lang.value)
        data.setdefault("preferred_response_language", preferred_lang)
        return ExtractedIssue(**data)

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
        is_new_topic = False

        if state.awaiting_resolution_confirmation:
            if any(re.search(pat, norm, re.IGNORECASE) for pat in _RESOLVED_PATTERNS) and not introduces_new_issue:
                return ExtractedIssue(
                    intent=MessageIntent.FOLLOW_UP_RESOLVED,
                    detected_language=detected_lang,
                    preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                    normalized_issue=state.current_issue or user_message.strip(),
                )
            if any(re.search(pat, norm, re.IGNORECASE) for pat in _FAILED_PATTERNS) and not (
                introduces_new_issue and ("actually" in norm or "also" in norm or "ايضا" in norm or "مشكلة اخرى" in norm)
            ):
                return ExtractedIssue(
                    intent=MessageIntent.FOLLOW_UP_FAILED,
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

        # 6. Ambiguity check (only when essential info is truly missing)
        vague_phrases = {
            "it is not working", "its not working", "not working", "help me", "i have an issue",
            "i have a problem", "something is broken", "لا يعمل", "عندي مشكلة", "ساعدني", "مش شغال",
        }
        if stripped in vague_phrases or (len(stripped.split()) <= 3 and not matched_en_queries and not application and not device and not error_codes):
            clarification = (
                "هل يمكنك توضيح الجهاز أو التطبيق الذي تواجه المشكلة فيه وما هي الأعراض أو رسالة الخطأ؟"
                if preferred_lang == "ar"
                else "Could you share which device or application is affected and what symptoms or error message you see?"
            )
            return ExtractedIssue(
                intent=MessageIntent.IT_ISSUE,
                detected_language=detected_lang,
                preferred_response_language=preferred_lang,  # type: ignore[arg-type]
                normalized_issue=user_message.strip(),
                is_ambiguous=True,
                missing_information=["device_or_application", "symptoms"],
                clarification_question=clarification,
                is_new_topic=is_new_topic,
            )

        en_query = " ".join(matched_en_queries) if matched_en_queries else user_message.strip()
        ar_query = " ".join(matched_ar_queries) if matched_ar_queries else user_message.strip()

        return ExtractedIssue(
            intent=MessageIntent.IT_ISSUE,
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
