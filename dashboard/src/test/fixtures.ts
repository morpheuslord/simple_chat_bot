import type { Admin, Bot, Permissions, Role } from "../api/types";
import { Access } from "../lib/access";

export const sampleBot: Bot = {
  id: "11111111-1111-1111-1111-111111111111",
  public_id: "b_abc",
  name: "Sales bot",
  enabled: true,
  allowed_origins: ["https://www.example.com", "https://*.example.org"],
  config: {
    persona: "friendly", purpose: "sell", instructions: "",
    restricted_topics: ["pricing"], restricted_patterns: ["secret\\d+"],
    look: {
      title: "Hi", logo_media_id: null, bubble_icon_media_id: null, bubble_position: "bottom-right",
      colors: { accent: "#112233", background: "#ffffff", text: "#000000", user_bubble: null, bot_bubble: null, header_background: null },
      greeting: "Hello", placeholder: "Ask", privacy_notice: "We log chats", theme: "auto",
      typography: { font: "system", size: 15 },
      shape: { panel_radius: 20, bubble_radius: 18, message_style: "bubbles", density: "comfortable", shadow: "soft" },
      panel: { width: 380, height: 588, offset_x: 24, offset_y: 24 },
      header: { style: "gradient", subtitle: "Usually replies instantly", show_avatar: true },
      launcher: { shape: "circle", size: 56, label: "", icon: "chat", teaser: "", teaser_delay_s: 0 },
      starter_questions: [],
    },
    limits: { max_message_chars: 500, messages_per_session: 10, bot_messages_per_minute: 60, daily_spend_cap_usd: "2.00", history_turns: 4, max_output_tokens: 400, answer_timeout_s: 15 },
    sales: { cta_links: [{ label: "Demo", url: "https://example.com/demo" }], contact: "sales@example.com" },
    models: { answer: { provider_id: "p1", model_name: "gpt-x" }, judge: { provider_id: "p1", model_name: "gpt-mini" }, fallback: null },
    messages: { greeting: "Hello", refusal: "No", deflection: "Ask our team", not_in_knowledge: "Unknown", unavailable: "Down", pleasantry_replies: { hello: "Hi!" } },
    score_weights: { off_topic: 2 },
    extra_injection_patterns: [],
  },
};

/** A dashboard user as /auth/me and /admins return it; permissions default to the role's preset. */
export function sampleUser(role: Role, extra: Partial<Admin> & { permissions?: Permissions } = {}): Admin {
  return {
    id: `u-${role}`,
    email: `${role}@example.com`,
    is_active: true,
    role,
    permissions: Access.effective(role, extra.permissions ?? Access.none.permissions),
    totp_enrolled: true,
    totp_required: false,
    totp_enforced: false,
    created_at: "2026-01-01T00:00:00Z",
    ...extra,
  };
}
