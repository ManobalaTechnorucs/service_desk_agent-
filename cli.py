"""Terminal-based bilingual (English & Arabic) chat interface for local MVP testing."""

from __future__ import annotations

import asyncio
import uuid

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel

from main import build_agent

console = Console()


async def run_terminal_chat() -> None:
    """Run an interactive terminal chat session with the Service Desk Agent."""
    console.print(
        Panel.fit(
            "[bold cyan]Bilingual AI Service Desk Agent (EN / AR)[/bold cyan]\n"
            "Type your IT issue in English, Arabic, or both.\n"
            "Commands: [bold]/new[/bold] (new conversation), [bold]/exit[/bold] (quit)",
            border_style="cyan",
        )
    )

    agent = build_agent()
    user_id = "local_employee_01"
    conversation_id = f"cli-{uuid.uuid4().hex[:8]}"

    while True:
        try:
            user_input = console.input("\n[bold green]You:[/bold green] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Session ended.[/dim]")
            break

        if not user_input:
            continue
        if user_input.lower() in {"/exit", "exit", "quit"}:
            console.print("[dim]Goodbye![/dim]")
            break
        if user_input.lower() == "/new":
            conversation_id = f"cli-{uuid.uuid4().hex[:8]}"
            console.print(f"[yellow]Started new conversation: {conversation_id}[/yellow]")
            continue

        result = await agent.handle_message(
            user_id=user_id,
            conversation_id=conversation_id,
            message=user_input,
        )
        console.print(
            Panel(
                Markdown(result.reply),
                title=f"Service Desk ({result.preferred_language.upper()} | {result.action_taken})",
                border_style="blue",
            )
        )
        if result.actions:
            btn_line = "  ".join(
                f"[bold cyan][{idx}] {btn['label']}[/bold cyan]"
                for idx, btn in enumerate(result.actions, start=1)
            )
            console.print(f"Actions: {btn_line} [dim](type 1/2/3 or reply naturally)[/dim]")


def main() -> None:
    asyncio.run(run_terminal_chat())


if __name__ == "__main__":
    main()
