// Shapes shared across the widget. They mirror the public HTTP contract.

export type ErrorCode = "reverify" | "slow_down" | "blocked" | "unavailable" | "bad_request";

export type Theme = "light" | "dark" | "auto";

export interface BotLook {
  title?: string;
  logo_media_id?: string | null;
  logo_url?: string | null;
  bubble_icon_url?: string | null;
  bubble_position?: "left" | "right";
  colors?: { accent?: string; background?: string; text?: string };
  placeholder?: string;
  theme?: Theme;
}

export interface ScbConfig {
  bot_id: string;
  ticket: string;
  allowed_origins: string[];
  turnstile_site_key: string;
  look: BotLook;
  messages: { greeting: string; privacy_notice: string };
  max_message_chars: number;
}

export interface ChallengeResponse {
  challenge_id: string;
  nonce: string;
  action: "chat";
}

export interface VerifyResponse {
  session_key: string;
  expires_in: number;
  messages_left: number;
}

export interface ReplyImage {
  url: string;
  caption: string | null;
}

export interface ChatResponse {
  reply: string;
  label: string;
  images: ReplyImage[];
  messages_left: number;
  notice: "warning" | null;
}

export interface SessionState {
  session_key: string;
  seq: number;
  expires_at: number;
  // The server's idle window; every answered message starts it again.
  idle_ms: number;
  messages_left: number;
}

// Left in storage when the widget reloads its own page for a fresh ticket.
export interface ReconnectNote {
  // A message the visitor sent that still has to go out after the reload.
  pending: string | null;
}

export type Role = "user" | "bot" | "system";

export interface TranscriptEntry {
  role: Role;
  text: string;
  images?: ReplyImage[];
}

export class ApiError extends Error {
  constructor(
    public readonly code: ErrorCode,
    public readonly status: number,
    public readonly retryAfter: number | null = null,
    public readonly detail: string | null = null,
  ) {
    super(code);
    this.name = "ApiError";
  }
}
