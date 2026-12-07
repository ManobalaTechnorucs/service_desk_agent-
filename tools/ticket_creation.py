"""Tool 2: create_support_ticket for validated, idempotent ticket creation."""

from __future__ import annotations

from schemas.issue_schema import ConversationState, ExtractedIssue
from schemas.ticket_schema import TicketRequest, TicketResponse
from services.ticket_service import TicketService, compute_issue_idempotency_key


class TicketCreationTool:
    """Business tool for creating validated support tickets in ManageEngine (or Mock)."""

    def __init__(self, ticket_service: TicketService) -> None:
        self.ticket_service = ticket_service

    async def create_support_ticket(
        self,
        *,
        state: ConversationState,
        issue: ExtractedIssue,
        original_user_message: str,
        reason: str,
        priority: str = "Medium",
    ) -> TicketResponse:
        """Build a canonical TicketRequest and execute validated ticket creation."""
        subject_base = issue.normalized_issue or state.current_issue or "IT Support Request"
        subject = subject_base[:120]

        attempted = list(state.suggested_steps)
        description = (
            f"Issue: {subject_base}\n"
            f"Reason for ticket: {reason}\n"
            f"Device: {issue.device or state.device or 'Unspecified'}\n"
            f"Application: {issue.application or state.application or 'Unspecified'}\n"
            f"Error codes: {', '.join(issue.error_codes) if issue.error_codes else 'None'}"
        )

        idem_key = compute_issue_idempotency_key(
            state.user_id,
            state.conversation_id,
            subject,
        )

        request = TicketRequest(
            subject=subject,
            description=description,
            requester=state.user_id,
            category=issue.category_hint or "General",
            subcategory=issue.subcategory_hint or "General",
            priority=priority,  # type: ignore[arg-type]
            impact="Medium",
            urgency="High" if priority in {"High", "Urgent"} else "Medium",
            original_user_message=original_user_message,
            attempted_troubleshooting_steps=attempted,
            conversation_reference=state.conversation_id,
            idempotency_key=idem_key,
        )
        return await self.ticket_service.create_support_ticket(request)
