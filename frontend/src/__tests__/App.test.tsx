import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import i18n from "../i18n";
import * as api from "../services/api";

vi.mock("../services/api");

describe("IT Service Desk React UI", () => {
  beforeEach(async () => {
    vi.clearAllMocks();
    localStorage.clear();
    document.documentElement.lang = "en";
    document.documentElement.dir = "ltr";
    await i18n.changeLanguage("en");
    vi.mocked(api.checkBackendHealth).mockResolvedValue(true);
  });

  it("renders English welcome screen, live Connected status, and switches to RTL Arabic", async () => {
    render(<App />);

    expect(await screen.findByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("IT Service Desk")).toBeInTheDocument();
    expect(screen.getByText("Hello! How can I help you today?")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /العربية/i }));

    await waitFor(() => {
      expect(document.documentElement.lang).toBe("ar");
      expect(document.documentElement.dir).toBe("rtl");
    });
    expect(screen.getByText("مساعد الدعم الفني")).toBeInTheDocument();
    expect(screen.getByText("مرحباً! كيف يمكنني مساعدتك اليوم؟")).toBeInTheDocument();
  });

  it("displays solution card without source links and handles ticket confirmation flow", async () => {
    vi.mocked(api.sendChatMessage)
      .mockResolvedValueOnce({
        reply: "1. Restart your laptop.",
        preferred_language: "en",
        action_taken: "provide_solution",
        ticket_id: null,
        ticket: null,
        document_ids: ["KB-001"],
        sources: [{ document_id: "KB-001", title: "Slow Laptop Fix", url: "https://kb.local/KB-001" }],
        actions: null,
        ticket_draft: null,
      })
      .mockResolvedValueOnce({
        reply: "Preview",
        preferred_language: "en",
        action_taken: "pending_ticket_confirmation",
        ticket_id: null,
        ticket: null,
        document_ids: null,
        sources: null,
        actions: [
          { id: "confirm", label: "Confirm & Send" },
          { id: "edit", label: "Edit" },
          { id: "cancel", label: "Cancel" },
        ],
        ticket_draft: {
          draft_id: "DRAFT-1",
          version: 1,
          lifecycle_state: "PENDING_CONFIRMATION",
          subject: "Slow laptop",
          description: "Laptop is slow",
          requester: "emp_1",
          category: "Hardware",
          priority: "Medium",
          attempted_troubleshooting_steps: ["Restart laptop"],
        },
      })
      .mockResolvedValueOnce({
        reply: "Ticket created.",
        preferred_language: "en",
        action_taken: "create_ticket",
        ticket_id: "40263000000343001",
        ticket: {
          success: true,
          ticket_id: "40263000000343001",
          subject: "Slow laptop",
          status: "Open",
          priority: "Medium",
          is_simulated: false,
          ticket_url: "https://sdpondemand.manageengine.in/app/itdesk/ui/requests/40263000000343001/details",
        },
        document_ids: null,
        sources: null,
        actions: null,
        ticket_draft: null,
      });

    render(<App />);
    fireEvent.click(screen.getByText("My laptop is running slowly."));

    expect(await screen.findByText("Restart your laptop.")).toBeInTheDocument();
    expect(screen.queryByText("Slow Laptop Fix")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Issue Resolved/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Still Not Working/i }));
    expect(
      await screen.findByText("Would you like me to submit this ticket to the IT support team?"),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Confirm & Send/i }));
    expect(await screen.findByText("40263000000343001")).toBeInTheDocument();
    expect(screen.getByText("ManageEngine Ticket")).toBeInTheDocument();
  });
});
