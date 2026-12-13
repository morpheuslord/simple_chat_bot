// Shapes shared across the widget. They mirror the public HTTP contract.

export type ErrorCode = "reverify" | "slow_down" | "blocked" | "unavailable" | "bad_request";

export type Theme = "light" | "dark" | "auto";

export type FontPreset = "system" | "humanist" | "geometric" | "serif" | "mono" | "rounded";
export type LauncherIcon = "chat" | "sparkle" | "help" | "headset";

// The bot's look as the embed page sends it (core BotLook). Every field may be
// missing or junk; Look.ts falls back to the defaults that match the server's.
export interface BotLook {
  title?: string;
  logo_media_id?: string | null;
  logo_url?: string | null;
  bubble_icon_url?: string | null;
  bubble_position?: "left" | "right";
  colors?: {
    accent?: string;
    background?: string;
    text?: string;
    user_bubble?: string | null;
    bot_bubble?: string | null;
    header_background?: string | null;
  };
  placeholder?: string;
  theme?: Theme;
  typography?: { font?: FontPreset; size?: number };
  shape?: {
    panel_radius?: number;
    bubble_radius?: number;
    message_style?: "bubbles" | "flat";
    density?: "compact" | "comfortable";
    shadow?: "none" | "soft" | "strong";
  };
  panel?: { width?: number; height?: number; offset_x?: number; offset_y?: number };
  header?: { style?: "solid" | "gradient" | "minimal"; subtitle?: string; show_avatar?: boolean };
  launcher?: {
    shape?: "circle" | "rounded-square" | "pill";
    size?: number;
    label?: string;
    icon?: LauncherIcon;
    teaser?: string;
    teaser_delay_s?: number;
  };
  starter_questions?: string[];
}

// What the bubble iframe needs from the host page, in CSS pixels. The widget
// sends it as "scb:layout"; the loader clamps every number before using it.
export interface FrameLayout {
  side: "left" | "right";
  // Distance from the viewport edge to the frame.
  margin_x: number;
  margin_y: number;
  closed_width: number;
  closed_height: number;
  open_width: number;
  open_height: number;
}

export interface ScbConfig {
  bot_id: string;
  ticket: string;
  allowed_origins: string[];
  turnstile_site_key: string;
  look: BotLook;
  messages: { greeting: string; privacy_notice: string };
  max_message_chars: number;
  // Draw ```mermaid blocks in replies; only an explicit false turns it off.
  diagrams?: boolean;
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
    // A ban's reference code (e.g. "B-1A2B3C4D") the visitor can quote to the
    // site owner; only a "blocked" answer carries one, and it may be missing.
    public readonly reference: string | null = null,
  ) {
    super(code);
    this.name = "ApiError";
  }
}
