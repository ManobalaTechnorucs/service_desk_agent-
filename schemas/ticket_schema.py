"""Pydantic schemas for support ticket creation and ManageEngine integration."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class TicketLifecycleState(str, Enum):
    """Lifecycle states for mandatory ticket confirmation."""

    DRAFT = "DRAFT"
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    CONFIRMED = "CONFIRMED"
    SUBMITTING = "SUBMITTING"
    CREATED = "CREATED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class TicketDraft(BaseModel):
    """Versioned ticket draft bound to a specific user and conversation."""

    draft_id: str
    version: int = 1
    lifecycle_state: TicketLifecycleState = TicketLifecycleState.DRAFT
    subject: str = Field(..., min_length=3, max_length=250)
    description: str = Field(..., min_length=5)
    requester: str = Field(..., min_length=1)
    category: str = "General"
    subcategory: str = "General"
    priority: Literal["Low", "Medium", "High", "Urgent"] = "Medium"
    impact: Literal["Low", "Medium", "High"] = "Medium"
    urgency: Literal["Low", "Medium", "High"] = "Medium"
    original_user_message: str = ""
    attempted_troubleshooting_steps: list[str] = Field(default_factory=list)
    conversation_reference: str = ""
    confirmed_version: int | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TicketRequest(BaseModel):
    """Internal canonical ticket payload before ManageEngine schema mapping."""

    subject: str = Field(..., min_length=3, max_length=250)
    description: str = Field(..., min_length=5)
    requester: str = Field(..., min_length=1)
    category: str = "General"
    subcategory: str = "General"
    priority: Literal["Low", "Medium", "High", "Urgent"] = "Medium"
    impact: Literal["Low", "Medium", "High"] = "Medium"
    urgency: Literal["Low", "Medium", "High"] = "Medium"
    original_user_message: str = ""
    attempted_troubleshooting_steps: list[str] = Field(default_factory=list)
    conversation_reference: str = ""
    idempotency_key: str = ""


class TicketResponse(BaseModel):
    """Validated response returned after ticket creation."""

    success: bool
    ticket_id: str | None = None
    subject: str = ""
    status: str = ""
    priority: str = ""
    technician: str | None = None
    is_simulated: bool = False
    is_duplicate: bool = False
    message: str = ""
    error_detail: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    related_tickets: list["TicketResponse"] = Field(default_factory=list)
