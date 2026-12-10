import { useEffect, useRef } from "react";
import { AlertCircle, Bot } from "lucide-react";
import ReactMarkdown from "react-markdown";
import { useTranslation } from "react-i18next";

import type { ChatMessage } from "../types/chat";
import { SolutionCard } from "./SolutionCard";
import { TicketPreviewCard } from "./TicketPreviewCard";
import { TicketSuccessCard } from "./TicketSuccessCard";

interface MessageListProps {
  messages: ChatMessage[];
  isLoading: boolean;
  onQuickReply: (text: string) => void;
}

export function MessageList({ messages, isLoading, onQuickReply }: MessageListProps) {
  const { t } = useTranslation();
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isLoading]);

  const lastMessageId = messages.length > 0 ? messages[messages.length - 1].id : null;

  return (
    <div className="mx-auto w-full max-w-[800px] flex-1 space-y-4 px-3 py-4 sm:space-y-5 sm:px-4 sm:py-6">
      {messages.map((msg) => {
        const isUser = msg.role === "user";
        const isLatestAssistant = !isUser && msg.id === lastMessageId;

        if (isUser) {
          return (
            <div key={msg.id} className="flex justify-end">
              <div
                dir="auto"
                className="max-w-[88%] break-words rounded-2xl rounded-ee-sm bg-violet-700 px-3.5 py-2.5 text-sm leading-relaxed text-white shadow-sm sm:max-w-[80%] sm:px-4"
              >
                {msg.content}
              </div>
            </div>
          );
        }

        const isSolution = msg.actionTaken === "provide_solution";
        const hasPendingDraft =
          Boolean(msg.ticketDraft) &&
          (msg.actionTaken === "pending_ticket_confirmation" ||
            msg.actionTaken === "pending_security_ticket_confirmation" ||
            msg.actionTaken === "ask_confirmation_clarification" ||
            msg.actionTaken === "ask_ticket_edit_details");
        const hasCreatedTicket =
          Boolean(msg.ticketResult?.success && msg.ticketResult?.ticket_id) &&
          msg.actionTaken === "create_ticket";

        return (
          <div key={msg.id} className="flex items-start gap-2 sm:gap-3">
            <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-slate-200 bg-white text-violet-700 shadow-sm sm:h-8 sm:w-8">
              {msg.isError ? (
                <AlertCircle className="h-3.5 w-3.5 text-rose-600 sm:h-4 sm:w-4" />
              ) : (
                <Bot className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
              )}
            </div>

            <div
              className={`min-w-0 max-w-[90%] flex-1 rounded-2xl rounded-ss-sm border p-3 shadow-sm sm:max-w-[86%] sm:p-4 ${
                msg.isError
                  ? "border-rose-200 bg-rose-50/70 text-rose-900"
                  : "border-slate-200 bg-white text-slate-800"
              }`}
            >
              {!hasPendingDraft && (
                <div dir="auto" className="markdown-body text-sm break-words">
                  <ReactMarkdown>{msg.content}</ReactMarkdown>
                </div>
              )}

              {isSolution && (
                <SolutionCard
                  sources={msg.sources}
                  showResolutionButtons={isLatestAssistant}
                  disabled={isLoading}
                  onResolved={() => onQuickReply(t("chat.issueResolved"))}
                  onNotWorking={() => onQuickReply(t("chat.stillNotWorking"))}
                />
              )}

              {hasPendingDraft && msg.ticketDraft && (
                <TicketPreviewCard
                  draft={msg.ticketDraft}
                  isActive={isLatestAssistant}
                  disabled={isLoading}
                  onConfirm={() => onQuickReply(t("ticketPreview.confirmSend"))}
                  onEditSubmit={(editInstruction) => onQuickReply(editInstruction)}
                  onCancel={() => onQuickReply(t("ticketPreview.cancel"))}
                />
              )}

              {hasCreatedTicket && msg.ticketResult && (
                <TicketSuccessCard ticket={msg.ticketResult} />
              )}
            </div>
          </div>
        );
      })}

      {isLoading && (
        <div className="flex items-start gap-3">
          <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-slate-200 bg-white text-violet-700 shadow-sm">
            <Bot className="h-4 w-4" />
          </div>
          <div className="inline-flex items-center gap-2 rounded-2xl rounded-ss-sm border border-slate-200 bg-white px-4 py-3 text-xs font-medium text-slate-500 shadow-sm">
            <span className="flex gap-1">
              <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-violet-500 [animation-delay:-0.3s]" />
              <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-violet-500 [animation-delay:-0.15s]" />
              <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-violet-500" />
            </span>
            <span>{t("chat.typing")}</span>
          </div>
        </div>
      )}

      <div ref={bottomRef} />
    </div>
  );
}
