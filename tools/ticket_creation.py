"""Tool 2: confirmation-gated ticket draft preparation and validated submission."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from schemas.issue_schema import ConversationState, ExtractedIssue
from schemas.ticket_schema import (
    TicketDraft,
    TicketLifecycleState,
    TicketRequest,
    TicketResponse,
)
from security.sanitizer import redact_sensitive_data
from services.ticket_service import TicketService, compute_issue_idempotency_key

CONFIRMATION_TTL_MINUTES = 15


class TicketCreationTool:
    """Business tool enforcing draft -> confirmation -> submission for support tickets."""

    def __init__(self, ticket_service: TicketService) -> None:
        self.ticket_service = ticket_service

    def prepare_ticket_draft(
        self,
        *,
        state: ConversationState,
        issue: ExtractedIssue,
        original_user_message: str,
        reason: str,
        priority: str = "Medium",
    ) -> TicketDraft:
        """Create a versioned TicketDraft in PENDING_CONFIRMATION state without calling ManageEngine."""
        raw_subject = issue.normalized_issue or state.current_issue or "IT Support Request"
        subject = redact_sensitive_data(raw_subject)[:120]
        attempted = [redact_sensitive_data(s) for s in state.suggested_steps]

        description = redact_sensitive_data(
            f"Issue: {subject}\n"
            f"Reason for escalation: {reason}\n"
            f"Device: {issue.device or state.device or 'Unspecified'}\n"
            f"Application: {issue.application or state.application or 'Unspecified'}\n"
            f"Error codes: {', '.join(issue.error_codes) if issue.error_codes else 'None'}"
        )

        now = datetime.now(timezone.utc)
        return TicketDraft(
            draft_id=f"DRAFT-{uuid.uuid4().hex[:10].upper()}",
            version=1,
            lifecycle_state=TicketLifecycleState.PENDING_CONFIRMATION,
            subject=subject,
            description=description,
            requester=state.user_id,
            category=issue.category_hint or "General",
            subcategory=issue.subcategory_hint or "General",
            priority=priority,  # type: ignore[arg-type]
            impact="Medium",
            urgency="High" if priority in {"High", "Urgent"} else "Medium",
            original_user_message=redact_sensitive_data(original_user_message),
            attempted_troubleshooting_steps=attempted,
            conversation_reference=state.conversation_id,
            confirmed_version=None,
            created_at=now,
            expires_at=now + timedelta(minutes=CONFIRMATION_TTL_MINUTES),
        )

    def revise_ticket_draft(
        self,
        draft: TicketDraft,
        *,
        subject: str | None = None,
        description: str | None = None,
        priority: str | None = None,
        category: str | None = None,
    ) -> TicketDraft:
        """Update draft fields, increment version, and invalidate any prior confirmation."""
        now = datetime.now(timezone.utc)
        new_priority = priority if priority in {"Low", "Medium", "High", "Urgent"} else draft.priority
        return draft.model_copy(
            update={
                "version": draft.version + 1,
                "lifecycle_state": TicketLifecycleState.PENDING_CONFIRMATION,
                "subject": redact_sensitive_data(subject)[:120] if subject else draft.subject,
                "description": redact_sensitive_data(description) if description else draft.description,
                "priority": new_priority,
                "category": category or draft.category,
                "confirmed_version": None,
                "expires_at": now + timedelta(minutes=CONFIRMATION_TTL_MINUTES),
            }
        )

    async def submit_confirmed_ticket(self, state: ConversationState) -> TicketResponse:
        """Submit a ticket ONLY if the draft is valid, unexpired, and explicitly confirmed."""
        draft = state.pending_ticket_draft
        if draft is None:
            return TicketResponse(
                success=False,
                status="Rejected",
                message="No pending ticket draft found to submit.",
                error_detail="Missing pending_ticket_draft.",
            )

        if draft.expires_at < datetime.now(timezone.utc):
            draft.lifecycle_state = TicketLifecycleState.CANCELLED
            return TicketResponse(
                success=False,
                status="Expired",
                message="This ticket confirmation has expired.",
                error_detail="Confirmation expired.",
            )

        # Bind confirmation strictly to the current draft version
        draft.lifecycle_state = TicketLifecycleState.CONFIRMED
        draft.confirmed_version = draft.version

        idem_key = compute_issue_idempotency_key(
            draft.requester,
            draft.conversation_reference,
            f"{draft.draft_id}:v{draft.version}",
        )
        request = TicketRequest(
            subject=draft.subject,
            description=draft.description,
            requester=draft.requester,
            category=draft.category,
            subcategory=draft.subcategory,
            priority=draft.priority,
            impact=draft.impact,
            urgency=draft.urgency,
            original_user_message=draft.original_user_message,
            attempted_troubleshooting_steps=draft.attempted_troubleshooting_steps,
            conversation_reference=draft.conversation_reference,
            idempotency_key=idem_key,
        )
        return await self.ticket_service.create_support_ticket(request, confirmed_draft=draft)

    async def get_ticket_status(self, ticket_id: str) -> TicketResponse:
        """Look up the live status of an existing support ticket by ID."""
        return await self.ticket_service.get_ticket_status(ticket_id)

    async def get_latest_ticket(self, requester: str = "") -> TicketResponse:
        """Look up the most recent support ticket for the requester."""
        return await self.ticket_service.get_latest_ticket(requester)

    async def find_ticket_by_issue(self, issue_query: str, requester: str = "") -> TicketResponse:
        """Look up a support ticket matching the user's reported issue."""
        return await self.ticket_service.find_ticket_by_issue(issue_query, requester)
