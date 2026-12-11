import { CheckCircle2, XCircle } from "lucide-react";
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
  showResolutionButtons,
  disabled,
  onResolved,
  onNotWorking,
}: SolutionCardProps) {
  const { t } = useTranslation();

  if (!showResolutionButtons) {
    return null;
  }

  return (
    <div className="mt-3 space-y-3 border-t border-slate-100 pt-3">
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
    </div>
  );
}
