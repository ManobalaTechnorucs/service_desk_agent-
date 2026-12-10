import { CheckCircle2, ExternalLink } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { TicketResult } from "../types/chat";

interface TicketSuccessCardProps {
  ticket: TicketResult;
}

export function TicketSuccessCard({ ticket }: TicketSuccessCardProps) {
  const { t } = useTranslation();

  if (!ticket.success || !ticket.ticket_id) {
    return null;
  }

  return (
    <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/60 p-4 text-start">
      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-emerald-800">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span className="text-xs font-semibold">{t("ticketResult.title")}</span>
        </div>
        <span
          className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
            ticket.is_simulated
              ? "bg-amber-100 text-amber-800"
              : "bg-emerald-100 text-emerald-800"
          }`}
        >
          {ticket.is_simulated ? t("ticketResult.simulatedBadge") : t("ticketResult.liveBadge")}
        </span>
      </div>

      <dl className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
        <div>
          <dt className="font-semibold text-slate-500">{t("ticketResult.ticketId")}</dt>
          <dd className="mt-0.5 font-mono text-sm font-semibold text-slate-900">
            {ticket.ticket_id}
          </dd>
        </div>
        <div>
          <dt className="font-semibold text-slate-500">{t("ticketResult.status")}</dt>
          <dd className="mt-0.5 font-medium text-slate-800">{ticket.status}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="font-semibold text-slate-500">{t("ticketResult.subject")}</dt>
          <dd dir="auto" className="mt-0.5 font-medium text-slate-800">
            {ticket.subject}
          </dd>
        </div>
        {ticket.priority && (
          <div>
            <dt className="font-semibold text-slate-500">{t("ticketResult.priority")}</dt>
            <dd className="mt-0.5 font-medium text-slate-800">{ticket.priority}</dd>
          </div>
        )}
      </dl>

      {ticket.ticket_url && (
        <div className="mt-3 border-t border-emerald-200/70 pt-2.5">
          <a
            href={ticket.ticket_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-violet-700 hover:underline"
          >
            <span>{t("ticketResult.openInPortal")}</span>
            <ExternalLink className="h-3.5 w-3.5" />
          </a>
        </div>
      )}
    </div>
  );
}
