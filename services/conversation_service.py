"""Conversation state management service ensuring strict per-user context isolation."""

from __future__ import annotations

from datetime import datetime, timezone

from database.conversation_store import ConversationStore
from schemas.issue_schema import ConversationState, ConversationTurn
from security.sanitizer import redact_sensitive_data


class ConversationService:
    """Manages active support conversation state for independent users."""

    def __init__(self, store: ConversationStore) -> None:
        self.store = store

    def get_or_create(
        self,
        *,
        user_id: str,
        conversation_id: str,
        user_access_groups: list[str] | None = None,
    ) -> ConversationState:
        """Fetch existing state for (user_id, conversation_id) or initialize a fresh one."""
        existing = self.store.load(user_id=user_id, conversation_id=conversation_id)
        if existing is not None:
            if user_access_groups is not None:
                existing.user_access_groups = user_access_groups
            return existing

        state = ConversationState(
            conversation_id=conversation_id,
            user_id=user_id,
            user_access_groups=user_access_groups or ["all_employees"],
        )
        self.store.save(state)
        return state

    def append_turn(
        self,
        state: ConversationState,
        role: str,
        content: str,
    ) -> ConversationState:
        """Append a redacted message turn and persist state."""
        safe_content = redact_sensitive_data(content)
        state.history.append(ConversationTurn(role=role, content=safe_content))  # type: ignore[arg-type]
        state.updated_at = datetime.now(timezone.utc)
        self.store.save(state)
        return state

    def save(self, state: ConversationState) -> None:
        state.updated_at = datetime.now(timezone.utc)
        self.store.save(state)

    def reset_topic_for_new_issue(self, state: ConversationState) -> ConversationState:
        """Clear previous issue-specific tracking when user switches to a new IT issue."""
        state.current_issue = None
        state.normalized_issue = None
        state.retrieved_document_ids = []
        state.suggested_steps = []
        state.awaiting_resolution_confirmation = False
        state.solution_worked = None
        state.pending_clarification = None
        state.pending_missing_fields = []
        return state
