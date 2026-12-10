import { useState } from "react";
import { Check, Pencil, X } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { TicketDraft } from "../types/chat";

interface TicketPreviewCardProps {
  draft: TicketDraft;
  isActive: boolean;
  disabled: boolean;
  onConfirm: () => void;
  onEditSubmit: (editInstruction: string) => void;
  onCancel: () => void;
}

export function TicketPreviewCard({
  draft,
  isActive,
  disabled,
  onConfirm,
  onEditSubmit,
  onCancel,
}: TicketPreviewCardProps) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [subject, setSubject] = useState(draft.subject);
  const [priority, setPriority] = useState<TicketDraft["priority"]>(draft.priority);

  const handleSaveEdit = () => {
    const parts: string[] = [];
    if (subject.trim() && subject.trim() !== draft.subject) {
      parts.push(`change subject to ${subject.trim()}`);
    }
    if (priority !== draft.priority) {
      parts.push(`change priority to ${priority}`);
    }
    const instruction = parts.length > 0 ? parts.join(" and ") : `change subject to ${subject.trim()}`;
    setEditing(false);
    onEditSubmit(instruction);
  };

  return (
    <div className="mt-3 rounded-xl border border-violet-200 bg-slate-50/70 p-4 text-start">
      <div className="mb-3 flex items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-violet-700">
          {t("ticketPreview.title")}
        </span>
        <span className="rounded-full bg-violet-100 px-2 py-0.5 text-[11px] font-semibold text-violet-700">
          {t("ticketPreview.version", { version: draft.version })}
        </span>
      </div>

      {!editing ? (
        <dl className="space-y-2 text-xs text-slate-700">
          <div>
            <dt className="font-semibold text-slate-500">{t("ticketPreview.subject")}</dt>
            <dd dir="auto" className="mt-0.5 text-sm font-medium text-slate-900">
              {draft.subject}
            </dd>
          </div>
          <div>
            <dt className="font-semibold text-slate-500">{t("ticketPreview.description")}</dt>
            <dd dir="auto" className="mt-0.5 whitespace-pre-wrap text-slate-700">
              {draft.description}
            </dd>
          </div>
          <div className="grid grid-cols-1 gap-2 pt-1 sm:grid-cols-3">
            <div>
              <dt className="font-semibold text-slate-500">{t("ticketPreview.requester")}</dt>
              <dd className="mt-0.5 break-all text-slate-800">{draft.requester}</dd>
            </div>
            <div>
              <dt className="font-semibold text-slate-500">{t("ticketPreview.category")}</dt>
              <dd className="mt-0.5 text-slate-800">{draft.category}</dd>
            </div>
            <div>
              <dt className="font-semibold text-slate-500">{t("ticketPreview.priority")}</dt>
              <dd className="mt-0.5 font-semibold text-violet-700">{draft.priority}</dd>
            </div>
          </div>
          <div>
            <dt className="font-semibold text-slate-500">{t("ticketPreview.attemptedSteps")}</dt>
            <dd className="mt-0.5 text-slate-700">
              {draft.attempted_troubleshooting_steps.length > 0
                ? draft.attempted_troubleshooting_steps.join(", ")
                : t("ticketPreview.none")}
            </dd>
          </div>
        </dl>
      ) : (
        <div className="space-y-3 text-xs">
          <p className="font-semibold text-slate-700">{t("ticketPreview.editTitle")}</p>
          <div>
            <label className="mb-1 block font-medium text-slate-600">
              {t("ticketPreview.subject")}
            </label>
            <input
              type="text"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-violet-500 focus:outline-none"
            />
          </div>
          <div>
            <label className="mb-1 block font-medium text-slate-600">
              {t("ticketPreview.priority")}
            </label>
            <select
              value={priority}
              onChange={(e) => setPriority(e.target.value as TicketDraft["priority"])}
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-violet-500 focus:outline-none"
            >
              <option value="Low">Low</option>
              <option value="Medium">Medium</option>
              <option value="High">High</option>
              <option value="Urgent">Urgent</option>
            </select>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={disabled || !subject.trim()}
              onClick={handleSaveEdit}
              className="rounded-lg bg-violet-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-violet-800 disabled:opacity-50"
            >
              {t("ticketPreview.saveChanges")}
            </button>
            <button
              type="button"
              onClick={() => setEditing(false)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {t("ticketPreview.cancelEdit")}
            </button>
          </div>
        </div>
      )}

      {isActive && !editing && (
        <div className="mt-4 border-t border-slate-200 pt-3">
          <p className="mb-2.5 text-xs font-semibold text-slate-800">
            {t("ticketPreview.question")}
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={disabled}
              onClick={onConfirm}
              className="inline-flex items-center gap-1.5 rounded-lg bg-violet-700 px-3.5 py-1.5 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-violet-800 disabled:opacity-50"
            >
              <Check className="h-3.5 w-3.5" />
              <span>{t("ticketPreview.confirmSend")}</span>
            </button>
            <button
              type="button"
              disabled={disabled}
              onClick={() => {
                setSubject(draft.subject);
                setPriority(draft.priority);
                setEditing(true);
              }}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-100 disabled:opacity-50"
            >
              <Pencil className="h-3.5 w-3.5" />
              <span>{t("ticketPreview.edit")}</span>
            </button>
            <button
              type="button"
              disabled={disabled}
              onClick={onCancel}
              className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 transition-colors hover:bg-rose-50 disabled:opacity-50"
            >
              <X className="h-3.5 w-3.5" />
              <span>{t("ticketPreview.cancel")}</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
