import { Globe, Headphones, RotateCcw } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { BackendConnectionStatus } from "../types/chat";

interface HeaderProps {
  connectionStatus: BackendConnectionStatus;
  onNewChat: () => void;
  onToggleLanguage: () => void;
}

export function Header({
  connectionStatus,
  onNewChat,
  onToggleLanguage,
}: HeaderProps) {
  const { t } = useTranslation();

  const statusStyles: Record<BackendConnectionStatus, { dot: string; text: string; label: string }> = {
    connected: {
      dot: "bg-emerald-500",
      text: "text-emerald-700",
      label: t("app.status.connected"),
    },
    checking: {
      dot: "bg-amber-400 animate-pulse",
      text: "text-amber-700",
      label: t("app.status.checking"),
    },
    disconnected: {
      dot: "bg-rose-500",
      text: "text-rose-700",
      label: t("app.status.disconnected"),
    },
  };

  const currentStatus = statusStyles[connectionStatus];

  return (
    <header className="z-20 w-full shrink-0 border-b border-slate-200 bg-white">
      <div className="mx-auto flex min-h-14 w-full max-w-[800px] flex-wrap items-center justify-between gap-2 px-3 py-2 sm:h-16 sm:flex-nowrap sm:px-4">
        <div className="flex min-w-0 items-center gap-2.5 sm:gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-violet-700 text-white shadow-sm sm:h-10 sm:w-10">
            <Headphones className="h-4 w-4 sm:h-5 sm:w-5" />
          </div>
          <div className="min-w-0 text-start">
            <h1 className="truncate text-sm font-semibold leading-tight text-slate-900 sm:text-base">
              {t("app.name")}
            </h1>
            <p className="truncate text-[11px] text-slate-500 sm:text-xs">{t("app.subtitle")}</p>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1.5 sm:gap-3">
          <div
            className="flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium sm:px-2.5 sm:text-xs"
            aria-live="polite"
            title={currentStatus.label}
          >
            <span className={`h-2 w-2 shrink-0 rounded-full ${currentStatus.dot}`} />
            <span className={`hidden sm:inline ${currentStatus.text}`}>{currentStatus.label}</span>
          </div>

          <button
            type="button"
            onClick={onNewChat}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-medium text-slate-700 transition-colors hover:bg-slate-50 sm:px-3 sm:text-xs"
          >
            <RotateCcw className="h-3.5 w-3.5 shrink-0" />
            <span>{t("app.newChat")}</span>
          </button>

          <button
            type="button"
            onClick={onToggleLanguage}
            className="inline-flex items-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50 px-2.5 py-1.5 text-[11px] font-semibold text-violet-700 transition-colors hover:bg-violet-100 sm:px-3 sm:text-xs"
          >
            <Globe className="h-3.5 w-3.5 shrink-0" />
            <span>{t("app.switchLanguage")}</span>
          </button>
        </div>
      </div>
    </header>
  );
}
