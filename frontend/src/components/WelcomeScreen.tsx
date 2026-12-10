import { Bot, Laptop, LifeBuoy, Wifi } from "lucide-react";
import { useTranslation } from "react-i18next";

interface WelcomeScreenProps {
  onSelectSuggestion: (question: string) => void;
}

export function WelcomeScreen({ onSelectSuggestion }: WelcomeScreenProps) {
  const { t } = useTranslation();
  const suggestions = t("welcome.suggestions", { returnObjects: true }) as string[];
  const icons = [Laptop, Wifi, LifeBuoy];

  return (
    <div className="flex flex-1 flex-col items-center justify-center px-4 py-10 text-center">
      <div className="mb-5 flex h-14 w-14 items-center justify-center rounded-2xl bg-violet-100 text-violet-700 shadow-sm">
        <Bot className="h-7 w-7" />
      </div>

      <h2 className="mb-2 text-xl font-semibold text-slate-900 sm:text-2xl">
        {t("welcome.heading")}
      </h2>
      <p className="mb-8 max-w-md text-sm leading-relaxed text-slate-500">
        {t("welcome.description")}
      </p>

      <div className="grid w-full max-w-[680px] grid-cols-1 gap-3 sm:grid-cols-3">
        {suggestions.map((question, idx) => {
          const Icon = icons[idx % icons.length];
          return (
            <button
              key={question}
              type="button"
              onClick={() => onSelectSuggestion(question)}
              className="flex flex-col items-start gap-2 rounded-xl border border-slate-200 bg-white p-4 text-start text-sm font-medium text-slate-700 shadow-sm transition-colors hover:border-violet-300 hover:bg-violet-50/40"
            >
              <Icon className="h-4 w-4 shrink-0 text-violet-700" />
              <span className="leading-snug">{question}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
