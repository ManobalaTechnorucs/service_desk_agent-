export type BackendConnectionStatus = "checking" | "connected" | "disconnected";

export interface SourceReference {
  document_id: string;
  title: string;
  url: string;
}

export interface ActionButton {
  id: string;
  label: string;
}

export interface TicketDraft {
  draft_id: string;
  version: number;
  lifecycle_state: string;
  subject: string;
  description: string;
  requester: string;
  category: string;
  subcategory?: string;
  priority: "Low" | "Medium" | "High" | "Urgent";
  attempted_troubleshooting_steps: string[];
  confirmed_version?: number | null;
  expires_at?: string;
}

export interface TicketResult {
  success: boolean;
  ticket_id: string | null;
  subject: string;
  status: string;
  priority?: string;
  is_simulated: boolean;
  is_duplicate?: boolean;
  ticket_url?: string;
  message?: string;
  error_detail?: string | null;
}

export interface ChatRequestPayload {
  user_id: string;
  conversation_id: string;
  message: string;
  preferred_language: "en" | "ar";
}

export interface ChatResponsePayload {
  reply: string;
  preferred_language: string;
  action_taken: string;
  ticket_id: string | null;
  ticket: TicketResult | null;
  document_ids: string[] | null;
  sources: SourceReference[] | null;
  actions: ActionButton[] | null;
  ticket_draft: TicketDraft | null;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  actionTaken?: string;
  sources?: SourceReference[] | null;
  ticketDraft?: TicketDraft | null;
  ticketResult?: TicketResult | null;
  isError?: boolean;
  timestamp: string;
}
