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
