import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ChatInput } from "./components/ChatInput";
import { Header } from "./components/Header";
import { MessageList } from "./components/MessageList";
import { WelcomeScreen } from "./components/WelcomeScreen";
import { applyDocumentLanguage, type UILanguage } from "./i18n";
import { checkBackendHealth, sendChatMessage } from "./services/api";
import type { BackendConnectionStatus, ChatMessage } from "./types/chat";

function createSessionId(): string {
  return `web-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function getOrCreateUserId(): string {
  const key = "service_desk_user_id";
  try {
    const existing = localStorage.getItem(key);
    if (existing) return existing;
    const generated = `emp_${Math.random().toString(36).slice(2, 10)}`;
    localStorage.setItem(key, generated);
    return generated;
  } catch {
    return "web_employee_01";
  }
}

export function App() {
  const { t, i18n } = useTranslation();
  const [userId] = useState<string>(() => getOrCreateUserId());
  const [conversationId, setConversationId] = useState<string>(() => createSessionId());
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [inputValue, setInputValue] = useState<string>("");
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [connectionStatus, setConnectionStatus] = useState<BackendConnectionStatus>("checking");
  const isSubmittingRef = useRef<boolean>(false);
  const abortControllerRef = useRef<AbortController | null>(null);
  const activeConversationRef = useRef<string>(conversationId);

  useEffect(() => {
    activeConversationRef.current = conversationId;
  }, [conversationId]);

  const currentLang: UILanguage = i18n.language === "ar" ? "ar" : "en";

  const refreshHealth = useCallback(async () => {
    const ok = await checkBackendHealth();
    setConnectionStatus(ok ? "connected" : "disconnected");
  }, []);

  useEffect(() => {
    void refreshHealth();
    const timer = window.setInterval(() => {
      void refreshHealth();
    }, 30000);
    return () => window.clearInterval(timer);
  }, [refreshHealth]);

  const handleToggleLanguage = () => {
    const nextLang: UILanguage = currentLang === "en" ? "ar" : "en";
    applyDocumentLanguage(nextLang);
    void i18n.changeLanguage(nextLang);
  };

  const handleNewChat = () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    isSubmittingRef.current = false;
    setIsLoading(false);
    const nextSession = createSessionId();
    activeConversationRef.current = nextSession;
    setConversationId(nextSession);
    setMessages([]);
    setInputValue("");
  };

  const submitMessage = async (rawText: string) => {
    const text = rawText.trim();
    if (!text || isLoading || isSubmittingRef.current) return;

    isSubmittingRef.current = true;
    const targetSession = conversationId;
    const controller = new AbortController();
    abortControllerRef.current = controller;

    const userMsg: ChatMessage = {
      id: `u-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      role: "user",
      content: text,
      timestamp: new Date().toISOString(),
    };

    setMessages((prev) => [...prev, userMsg]);
    setInputValue("");
    setIsLoading(true);

    try {
      const resp = await sendChatMessage(
        {
          user_id: userId,
          conversation_id: targetSession,
          message: text,
          preferred_language: currentLang,
        },
        { signal: controller.signal },
      );

      // Stale-response protection if user clicked New Chat mid-flight
      if (activeConversationRef.current !== targetSession) {
        return;
      }

      setConnectionStatus("connected");

      const assistantMsg: ChatMessage = {
        id: `a-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        role: "assistant",
        content: resp.reply,
        actionTaken: resp.action_taken,
        sources: resp.sources,
        ticketDraft: resp.ticket_draft,
        ticketResult: resp.ticket,
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, assistantMsg]);
    } catch (err) {
      if (activeConversationRef.current !== targetSession) {
        return;
      }
      const isAbort = err instanceof DOMException && err.name === "AbortError";
      const errMsg: ChatMessage = {
        id: `err-${Date.now()}`,
        role: "assistant",
        content: isAbort ? t("chat.errorTimeout") : t("chat.errorGeneric"),
        isError: true,
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, errMsg]);
      void refreshHealth();
    } finally {
      if (activeConversationRef.current === targetSession) {
        setIsLoading(false);
      }
      isSubmittingRef.current = false;
    }
  };

  return (
    <div className="flex h-dvh w-full flex-col overflow-hidden bg-[#F8F9FB]">
      <Header
        connectionStatus={connectionStatus}
        onNewChat={handleNewChat}
        onToggleLanguage={handleToggleLanguage}
      />

      <main className="flex flex-1 flex-col overflow-y-auto overflow-x-hidden">
        {messages.length === 0 ? (
          <WelcomeScreen onSelectSuggestion={(q) => void submitMessage(q)} />
        ) : (
          <MessageList
            messages={messages}
            isLoading={isLoading}
            onQuickReply={(text) => void submitMessage(text)}
          />
        )}
      </main>

      <ChatInput
        value={inputValue}
        onChange={setInputValue}
        onSend={() => void submitMessage(inputValue)}
        disabled={isLoading}
      />
    </div>
  );
}

export default App;
