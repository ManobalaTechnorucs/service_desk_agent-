"""Pydantic schemas for language detection, issue extraction, and conversation state."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from schemas.ticket_schema import TicketDraft


class LanguageCode(str, Enum):
    ENGLISH = "en"
    ARABIC = "ar"
    MIXED = "mixed"


class MessageIntent(str, Enum):
    IT_ISSUE = "it_issue"
    TICKET_STATUS_INQUIRY = "ticket_status_inquiry"
    TICKET_CREATE_REQUEST = "ticket_create_request"
    TICKET_CONFIRM = "ticket_confirm"
    TICKET_EDIT = "ticket_edit"
    TICKET_CANCEL = "ticket_cancel"
    TICKET_AMBIGUOUS = "ticket_ambiguous"
    FOLLOW_UP_RESOLVED = "follow_up_resolved"
    FOLLOW_UP_FAILED = "follow_up_failed"
    CLARIFICATION_ANSWER = "clarification_answer"
    GREETING_OR_CASUAL = "greeting_or_casual"
    NON_IT_UNRELATED = "non_it_unrelated"
    SECURITY_INCIDENT = "security_incident"
    PROMPT_INJECTION = "prompt_injection"


class ConversationTransition(str, Enum):
    NEW_ISSUE = "new_issue"
    FOLLOW_UP_EXISTING = "follow_up_existing"
    ADDITIONAL_INFO_EXISTING = "additional_info_existing"
    AMBIGUOUS_ISSUE = "ambiguous_issue"
    ISSUE_RESOLUTION = "issue_resolution"
    TICKET_ESCALATION = "ticket_escalation"
    GENERAL_CONVERSATION = "general_conversation"


class ExtractedIssue(BaseModel):
    """Structured representation of a user's IT issue."""

    intent: MessageIntent = MessageIntent.IT_ISSUE
    transition_type: ConversationTransition = ConversationTransition.NEW_ISSUE
    detected_language: LanguageCode = LanguageCode.ENGLISH
    preferred_response_language: Literal["en", "ar"] = "en"
    normalized_issue: str = ""
    english_search_query: str = ""
    arabic_search_query: str = ""
    device: str | None = None
    application: str | None = None
    symptoms: list[str] = Field(default_factory=list)
    error_codes: list[str] = Field(default_factory=list)
    category_hint: str | None = None
    subcategory_hint: str | None = None
    is_ambiguous: bool = False
    missing_information: list[str] = Field(default_factory=list)
    clarification_question: str | None = None
    is_new_topic: bool = False
    multiple_issues_detected: list[str] = Field(default_factory=list)
    ticket_id: str | None = None
    ticket_edit_subject: str | None = None
    ticket_edit_description: str | None = None
    ticket_edit_priority: Literal["Low", "Medium", "High", "Urgent"] | None = None
    ticket_edit_category: str | None = None


class ConversationTurn(BaseModel):
    """Single message turn in a conversation."""

    role: Literal["user", "assistant", "system"]
    content: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ConversationState(BaseModel):
    """Independent conversation state per user session."""

    conversation_id: str
    user_id: str
    user_access_groups: list[str] = Field(default_factory=lambda: ["all_employees"])
    preferred_language: Literal["en", "ar"] = "en"
    current_issue: str | None = None
    normalized_issue: str | None = None
    device: str | None = None
    application: str | None = None
    error_messages: list[str] = Field(default_factory=list)
    retrieved_document_ids: list[str] = Field(default_factory=list)
    suggested_steps: list[str] = Field(default_factory=list)
    awaiting_resolution_confirmation: bool = False
    solution_worked: bool | None = None
    pending_clarification: str | None = None
    pending_missing_fields: list[str] = Field(default_factory=list)
    created_ticket_ids: list[str] = Field(default_factory=list)
    last_ticket_issue_hash: str | None = None
    pending_ticket_draft: TicketDraft | None = None
    history: list[ConversationTurn] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def reset_issue_context(self) -> None:
        """Clear issue-specific state when transitioning to a new issue while preserving user/session identity."""
        self.current_issue = None
        self.normalized_issue = None
        self.device = None
        self.application = None
        self.error_messages = []
        self.retrieved_document_ids = []
        self.suggested_steps = []
        self.awaiting_resolution_confirmation = False
        self.solution_worked = None
        self.pending_clarification = None
        self.pending_missing_fields = []
