"""Microsoft Teams Adaptive Cards builder placeholder (Phase 5)."""

from __future__ import annotations

from typing import Any


def build_solution_card(title: str, steps: list[str], reference: str) -> dict[str, Any]:
    """Build a basic Adaptive Card payload for Phase 5 Teams integration."""
    return {
        "type": "AdaptiveCard",
        "version": "1.5",
        "body": [
            {"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Medium"},
            {"type": "TextBlock", "text": "\n".join(steps), "wrap": True},
            {"type": "TextBlock", "text": f"Reference: {reference}", "isSubtle": True, "wrap": True},
        ],
    }


def build_ticket_confirmation_card(
    *,
    subject: str,
    description: str,
    requester: str,
    category: str,
    priority: str,
    attempted_steps: list[str],
    lang: str = "en",
) -> dict[str, Any]:
    """Build an Adaptive Card with Confirm & Send, Edit, and Cancel buttons."""
    is_ar = lang == "ar"
    return {
        "type": "AdaptiveCard",
        "version": "1.5",
        "body": [
            {
                "type": "TextBlock",
                "text": "معاينة تذكرة الدعم الفني" if is_ar else "Support Ticket Preview",
                "weight": "Bolder",
                "size": "Medium",
            },
            {
                "type": "FactSet",
                "facts": [
                    {"title": "الموضوع" if is_ar else "Subject", "value": subject},
                    {"title": "مقدم الطلب" if is_ar else "Requester", "value": requester},
                    {"title": "الفئة" if is_ar else "Category", "value": category},
                    {"title": "الأولوية" if is_ar else "Priority", "value": priority},
                    {
                        "title": "الخطوات المجربة" if is_ar else "Attempted Steps",
                        "value": ", ".join(attempted_steps) if attempted_steps else ("لا توجد" if is_ar else "None"),
                    },
                ],
            },
            {"type": "TextBlock", "text": description, "wrap": True},
            {
                "type": "TextBlock",
                "text": (
                    "هل ترغب في أن أقوم بإرسال هذه التذكرة إلى فريق دعم تكنولوجيا المعلومات؟"
                    if is_ar
                    else "Would you like me to submit this ticket to the IT support team?"
                ),
                "weight": "Bolder",
                "wrap": True,
            },
        ],
        "actions": [
            {
                "type": "Action.Submit",
                "title": "تأكيد وإرسال" if is_ar else "Confirm & Send",
                "style": "positive",
                "data": {"action": "confirm"},
            },
            {
                "type": "Action.Submit",
                "title": "تعديل" if is_ar else "Edit",
                "data": {"action": "edit"},
            },
            {
                "type": "Action.Submit",
                "title": "إلغاء" if is_ar else "Cancel",
                "style": "destructive",
                "data": {"action": "cancel"},
            },
        ],
    }
