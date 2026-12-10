import { CheckCircle2, ExternalLink, XCircle } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { SourceReference } from "../types/chat";

interface SolutionCardProps {
  sources?: SourceReference[] | null;
  showResolutionButtons: boolean;
  disabled: boolean;
  onResolved: () => void;
  onNotWorking: () => void;
}

export function SolutionCard({
  sources,
  showResolutionButtons,
  disabled,
  onResolved,
  onNotWorking,
}: SolutionCardProps) {
  const { t } = useTranslation();

  const validSources = (sources || []).filter((s) => s.title || s.url);

  if (validSources.length === 0 && !showResolutionButtons) {
    return null;
  }

  return (
    <div className="mt-3 space-y-3 border-t border-slate-100 pt-3">
      {validSources.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">
            {t("chat.sources")}
          </p>
          <div className="flex flex-wrap gap-2">
            {validSources.map((src) =>
              src.url ? (
                <a
                  key={`${src.document_id}-${src.url}`}
                  href={src.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-violet-700 transition-colors hover:bg-violet-50"
                >
                  <span>{src.title || src.document_id}</span>
                  <ExternalLink className="h-3 w-3 shrink-0" />
                </a>
              ) : (
                <span
                  key={src.document_id}
                  className="inline-flex items-center rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-600"
                >
                  {src.title || src.document_id}
                </span>
              ),
            )}
          </div>
        </div>
      )}

      {showResolutionButtons && (
        <div className="flex flex-wrap gap-2 pt-1">
          <button
            type="button"
            disabled={disabled}
            onClick={onResolved}
            className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-700 transition-colors hover:bg-emerald-100 disabled:opacity-50"
          >
            <CheckCircle2 className="h-3.5 w-3.5" />
            <span>{t("chat.issueResolved")}</span>
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={onNotWorking}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-50"
          >
            <XCircle className="h-3.5 w-3.5 text-rose-600" />
            <span>{t("chat.stillNotWorking")}</span>
          </button>
        </div>
      )}
    </div>
  );
}
