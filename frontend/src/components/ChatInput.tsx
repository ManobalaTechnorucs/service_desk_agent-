import { useEffect, useRef } from "react";
import { Send } from "lucide-react";
import { useTranslation } from "react-i18next";

const MAX_CHARS = 2000;

interface ChatInputProps {
  value: string;
  onChange: (val: string) => void;
  onSend: () => void;
  disabled: boolean;
}

export function ChatInput({ value, onChange, onSend, disabled }: ChatInputProps) {
  const { t } = useTranslation();
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const wasDisabledRef = useRef<boolean>(false);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [value]);

  // Automatically restore focus to the chat box after a reply arrives
  useEffect(() => {
    if (wasDisabledRef.current && !disabled) {
      textareaRef.current?.focus();
    }
    wasDisabledRef.current = disabled;
  }, [disabled]);

  // Focus chat box automatically if user starts typing anywhere outside another input
  useEffect(() => {
    const handleGlobalKeyDown = (e: KeyboardEvent) => {
      if (disabled || e.ctrlKey || e.metaKey || e.altKey) return;
      const active = document.activeElement;
      if (
        active &&
        (active.tagName === "INPUT" ||
          active.tagName === "TEXTAREA" ||
          active.tagName === "SELECT" ||
          (active as HTMLElement).isContentEditable)
      ) {
        return;
      }
      if (e.key.length === 1) {
        textareaRef.current?.focus();
      }
    };
    window.addEventListener("keydown", handleGlobalKeyDown);
    return () => window.removeEventListener("keydown", handleGlobalKeyDown);
  }, [disabled]);

  const trimmed = value.trim();
  const canSend = trimmed.length > 0 && !disabled && value.length <= MAX_CHARS;

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (canSend) onSend();
    }
  };

  return (
    <div className="z-10 w-full shrink-0 bg-[#F8F9FB] pt-2 pb-3 sm:pb-4">
      <div className="mx-auto max-w-[800px] px-3 sm:px-4">
        <div className="rounded-2xl border border-slate-200 bg-white p-2.5 shadow-sm focus-within:border-violet-400 focus-within:ring-2 focus-within:ring-violet-100 sm:p-3">
          <div className="flex items-end gap-2">
            <textarea
              ref={textareaRef}
              rows={1}
              value={value}
              maxLength={MAX_CHARS}
              onChange={(e) => onChange(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder={t("input.placeholder")}
              disabled={disabled}
              autoFocus
              dir="auto"
              className="max-h-40 min-h-[24px] flex-1 resize-none bg-transparent text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none disabled:opacity-60"
            />
            <button
              type="button"
              onClick={onSend}
              disabled={!canSend}
              aria-label={t("input.sendLabel")}
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-violet-700 text-white shadow-sm transition-colors hover:bg-violet-800 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400"
            >
              <Send className="h-4 w-4 rtl:-scale-x-100" />
            </button>
          </div>
        </div>

        <div className="mt-1.5 flex items-center justify-between gap-2 px-1 text-[11px] text-slate-400">
          <span className="truncate">{t("input.hint")}</span>
          <span className="shrink-0">{t("input.charCount", { count: value.length, max: MAX_CHARS })}</span>
        </div>
      </div>
    </div>
  );
}
