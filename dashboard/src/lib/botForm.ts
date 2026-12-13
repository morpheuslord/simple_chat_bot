import type { FieldError } from "../api/client";
import { LAUNCHER_ICONS, LOOK_FONTS, type Bot, type BotCacheSettings, type BotConfig, type BotLook } from "../api/types";
import { Format } from "./format";

export type FormErrors = Record<string, string>;

/** Text-friendly copy of a bot: lists become one item per line. Look sizes stay numbers (NaN while a box is empty). */
export interface BotDraft {
  name: string;
  enabled: boolean;
  allowedOrigins: string;
  persona: string;
  purpose: string;
  instructions: string;
  diagrams: boolean;
  restrictedTopics: string;
  restrictedPatterns: string;
  extraInjectionPatterns: string;
  ctaLinks: { label: string; url: string }[];
  contact: string;
  look: BotLook;
  limits: Record<keyof BotConfig["limits"], string>;
  cache: { enabled: boolean } & Record<Exclude<keyof BotCacheSettings, "enabled">, string>;
  messages: Omit<BotConfig["messages"], "pleasantry_replies"> & { pleasantry: { key: string; text: string }[] };
  scoreWeights: { key: string; value: string }[];
  models: { answer: string; judge: string; fallback: string };
}

export interface Range {
  min: number;
  max: number;
}

/** A bot's whole-number limits, as the server checks them (core BotLimits). */
export const LIMIT_RANGES = {
  max_message_chars: { min: 1, max: 4000 },
  messages_per_session: { min: 1, max: 1000 },
  bot_messages_per_minute: { min: 1, max: 100000 },
  history_turns: { min: 0, max: 50 },
  max_output_tokens: { min: 16, max: 16000 },
  answer_timeout_s: { min: 1, max: 120 },
} as const;

/** The answer cache's bounds, as the server checks them (core BotCache). */
export const CACHE_RANGES = {
  similarity_threshold: { min: 0.85, max: 0.99 },
  ttl_hours: { min: 1, max: 720 },
  max_entries: { min: 10, max: 1000 },
} as const;

const CACHE_DEFAULTS: BotCacheSettings = { enabled: true, similarity_threshold: 0.95, ttl_hours: 168, max_entries: 500 };

/** Server defaults for a bot's look (core BotLook). A bot saved before 0.1.1 is filled in from these. */
const LOOK_DEFAULTS: BotLook = {
  title: "Chat with us",
  logo_media_id: null,
  bubble_icon_media_id: null,
  bubble_position: "bottom-right",
  colors: { accent: "#3341D6", background: "#FFFFFF", text: "#111827", user_bubble: null, bot_bubble: null, header_background: null },
  greeting: "Hi! Ask me anything about our product.",
  placeholder: "Type your question...",
  privacy_notice: "Messages and your IP address are logged to run and protect this chat.",
  theme: "auto",
  typography: { font: "system", size: 15 },
  shape: { panel_radius: 20, bubble_radius: 18, message_style: "bubbles", density: "comfortable", shadow: "soft" },
  panel: { width: 380, height: 588, offset_x: 24, offset_y: 24 },
  header: { style: "gradient", subtitle: "Usually replies instantly", show_avatar: true },
  launcher: { shape: "circle", size: 56, label: "", icon: "chat", teaser: "", teaser_delay_s: 0 },
  starter_questions: [],
};

/** Server defaults for the rest of a new bot's config (core BotConfig). */
const CONFIG_DEFAULTS: BotConfig = {
  persona: "a knowledgeable, friendly technical salesperson",
  purpose: "",
  instructions: "",
  diagrams: true,
  restricted_topics: [],
  restricted_patterns: [],
  look: LOOK_DEFAULTS,
  limits: { max_message_chars: 500, messages_per_session: 10, bot_messages_per_minute: 60, daily_spend_cap_usd: "2.00", history_turns: 4, max_output_tokens: 400, answer_timeout_s: 15 },
  sales: { cta_links: [], contact: "" },
  models: null,
  messages: {
    greeting: "Hi! Ask me anything about our product.",
    refusal: "Sorry, I can only help with questions about our product and services.",
    deflection: "That's not something I can go into here, but our team will be happy to help.",
    not_in_knowledge: "I don't have that information. Our team will be happy to help.",
    unavailable: "Chat is unavailable right now. Please try again later.",
    pleasantry_replies: {
      greeting: "Hello! How can I help you today?",
      thanks: "You're welcome! Is there anything else I can help with?",
      goodbye: "Thanks for stopping by. Goodbye!",
    },
  },
  score_weights: {
    off_topic: 2, sensitive: 3, not_in_knowledge: 0, rate_limited: 3, failed_verification: 4,
    header_mismatch: 5, protocol_violation: 5, abusive: 6, injection: 8, tampering: 10,
  },
  extra_injection_patterns: [],
  cache: CACHE_DEFAULTS,
};

/** Whole-pixel (or whole-second) bounds of every numeric look field, as the server checks them. */
export const LOOK_RANGES = {
  typography: { size: { min: 13, max: 17 } },
  shape: { panel_radius: { min: 0, max: 28 }, bubble_radius: { min: 0, max: 28 } },
  panel: { width: { min: 320, max: 480 }, height: { min: 420, max: 720 }, offset_x: { min: 8, max: 64 }, offset_y: { min: 8, max: 64 } },
  launcher: { size: { min: 44, max: 72 }, teaser_delay_s: { min: 0, max: 120 } },
} as const;

/** Single-line look texts: trimmed by the server, no control characters, then capped (in characters). */
export const LOOK_LINES = {
  header: { subtitle: 80 },
  launcher: { label: 24, teaser: 140 },
} as const;

/** Allowed values of every look choice, in display order. */
export const LOOK_CHOICES = {
  bubble_position: ["bottom-right", "bottom-left"],
  theme: ["auto", "light", "dark"],
  font: LOOK_FONTS,
  message_style: ["bubbles", "flat"],
  density: ["comfortable", "compact"],
  shadow: ["none", "soft", "strong"],
  header_style: ["gradient", "solid", "minimal"],
  launcher_shape: ["circle", "rounded-square", "pill"],
  launcher_icon: LAUNCHER_ICONS,
} as const;

export const OPTIONAL_COLORS = ["user_bubble", "bot_bubble", "header_background"] as const;
export type OptionalColor = (typeof OPTIONAL_COLORS)[number];

/** The editor's steps, in order. Every form error key belongs to exactly one of them. */
export const BOT_STEPS = [
  { key: "identity", title: "Identity & embed", description: "Name, status and where it runs" },
  { key: "behaviour", title: "Persona & behaviour", description: "What it says and avoids" },
  { key: "look", title: "Look", description: "Colours, launcher, panel, chat" },
  { key: "sales", title: "Sales", description: "Calls to action and a human contact" },
  { key: "models", title: "Models & limits", description: "Models, quotas and scoring" },
  { key: "review", title: "Review & save", description: "What changed, what needs fixing" },
] as const;
export type BotStepKey = (typeof BOT_STEPS)[number]["key"];

// Error-key prefixes per step. The widget greeting is edited with the look, so it counts there.
const STEP_PREFIXES: [string, BotStepKey][] = [
  ["messages.greeting", "look"],
  ["look", "look"],
  ["name", "identity"],
  ["enabled", "identity"],
  ["allowedOrigins", "identity"],
  ["persona", "behaviour"],
  ["purpose", "behaviour"],
  ["instructions", "behaviour"],
  ["diagrams", "behaviour"],
  ["restrictedTopics", "behaviour"],
  ["restrictedPatterns", "behaviour"],
  ["extraInjectionPatterns", "behaviour"],
  ["messages", "behaviour"],
  ["pleasantry", "behaviour"],
  ["cta", "sales"],
  ["contact", "sales"],
  ["limits", "models"],
  ["cache", "models"],
  ["models", "models"],
  ["weight", "models"],
  ["scoreWeights", "models"],
];

// Server config paths (after "body.config.") that differ from the form's error keys.
const SERVER_PATHS: [RegExp, (m: RegExpMatchArray) => string][] = [
  [/^restricted_topics(\..*)?$/, () => "restrictedTopics"],
  [/^restricted_patterns(\..*)?$/, () => "restrictedPatterns"],
  [/^extra_injection_patterns(\..*)?$/, () => "extraInjectionPatterns"],
  [/^messages\.pleasantry_replies(\..*)?$/, () => "pleasantry"],
  [/^sales\.cta_links\.(\d+)\.(label|url)(\..*)?$/, (m) => `cta.${m[1]}.${m[2]}`],
  [/^sales\.cta_links(\..*)?$/, () => "cta"],
  [/^sales\.contact(\..*)?$/, () => "contact"],
  [/^score_weights(\..*)?$/, () => "scoreWeights"],
  [/^models(\..*)?$/, () => "models"],
  [/^(look|limits|messages|cache)\.(.+)$/, (m) => `${m[1]}.${m[2]}`],
  [/^(persona|purpose|instructions|diagrams)(\..*)?$/, (m) => m[1]!],
];

// Readable names for the review summary; anything missing is spelled out from its key.
const LABELS: Record<string, string> = {
  name: "Name",
  enabled: "Enabled",
  allowedOrigins: "Allowed origins",
  persona: "Persona",
  purpose: "Purpose",
  instructions: "Extra instructions",
  diagrams: "Diagrams in answers",
  restrictedTopics: "Topics to deflect",
  restrictedPatterns: "Keyword patterns",
  extraInjectionPatterns: "Extra injection patterns",
  ctaLinks: "Call-to-action links",
  contact: "Human contact",
  scoreWeights: "Score weights",
  models: "Models",
  "messages.pleasantry": "Pleasantry replies",
  "messages.greeting": "Greeting",
  "look.logo_media_id": "Logo",
  "look.bubble_icon_media_id": "Bubble icon",
  "look.starter_questions": "Starter questions",
  "look.launcher.teaser_delay_s": "Launcher teaser delay",
  "cache.enabled": "Answer cache",
  "cache.similarity_threshold": "Cache similarity threshold",
  "cache.ttl_hours": "Cache lifetime (hours)",
  "cache.max_entries": "Cache size (entries)",
};

// Same rule as the server: no C0 control characters (newlines, tabs) and no DEL.
// eslint-disable-next-line no-control-regex
const ONE_LINE = /^[^\x00-\x1f\x7f]*$/;
const CTA_URL = /^(https:\/\/[^\s/?#]+\S*|mailto:[^\s@]+@[^\s@]+)$/;

type Plain = Record<string, unknown>;
const isPlain = (v: unknown): v is Plain => typeof v === "object" && v !== null && !Array.isArray(v);

/** Converts between API bots and form drafts, and validates drafts before they are sent. */
export class BotForm {
  static readonly maxInstructions = 8000;
  static readonly maxListItems = 100;
  static readonly maxOrigins = 50;
  static readonly maxCtaLinks = 10;
  static readonly maxStarters = 4;
  static readonly modelSeparator = "::";

  static encodeModel(ref: { provider_id: string; model_name: string } | null | undefined): string {
    return ref ? `${ref.provider_id}${BotForm.modelSeparator}${ref.model_name}` : "";
  }

  static decodeModel(value: string): { provider_id: string; model_name: string } | null {
    const at = value.indexOf(BotForm.modelSeparator);
    if (at < 1) return null;
    const model_name = value.slice(at + BotForm.modelSeparator.length).trim();
    return model_name ? { provider_id: value.slice(0, at), model_name } : null;
  }

  /** A fresh copy of the server's look defaults. */
  static defaultLook(): BotLook {
    return BotForm.normalizeLook(undefined);
  }

  /**
   * Fills a stored look in with defaults, section by section, so a bot saved before a field
   * existed (or an odd API answer) still gives the editor every key. Returns a deep copy.
   */
  static normalizeLook(raw: unknown): BotLook {
    const src = isPlain(raw) ? raw : {};
    const out: Plain = {};
    for (const [key, fallback] of Object.entries(LOOK_DEFAULTS)) {
      const value = src[key];
      if (isPlain(fallback)) {
        // Known keys only: the server rejects anything extra.
        const given = isPlain(value) ? value : {};
        out[key] = Object.fromEntries(Object.entries(fallback).map(([k, d]) => [k, k in given ? given[k] : d]));
      }
      else if (Array.isArray(fallback)) out[key] = Array.isArray(value) ? value.map(String) : [];
      else out[key] = value === undefined ? fallback : value;
    }
    return out as BotLook;
  }

  static fromBot(bot: Bot): BotDraft {
    const c = bot.config;
    return {
      name: bot.name,
      enabled: bot.enabled,
      allowedOrigins: bot.allowed_origins.join("\n"),
      persona: c.persona,
      purpose: c.purpose,
      instructions: c.instructions,
      // Bots saved before the switch existed have diagrams on, like the server default.
      diagrams: c.diagrams ?? true,
      restrictedTopics: c.restricted_topics.join("\n"),
      restrictedPatterns: c.restricted_patterns.join("\n"),
      extraInjectionPatterns: c.extra_injection_patterns.join("\n"),
      ctaLinks: c.sales.cta_links.map((l) => ({ ...l })),
      contact: c.sales.contact,
      look: BotForm.normalizeLook(c.look),
      limits: Object.fromEntries(Object.entries(c.limits).map(([k, v]) => [k, String(v)])) as BotDraft["limits"],
      cache: BotForm.cacheDraft(c.cache),
      messages: {
        greeting: c.messages.greeting,
        refusal: c.messages.refusal,
        deflection: c.messages.deflection,
        not_in_knowledge: c.messages.not_in_knowledge,
        unavailable: c.messages.unavailable,
        pleasantry: Object.entries(c.messages.pleasantry_replies).map(([key, text]) => ({ key, text })),
      },
      scoreWeights: Object.entries(c.score_weights).map(([key, value]) => ({ key, value: String(value) })),
      models: {
        answer: BotForm.encodeModel(c.models?.answer),
        judge: BotForm.encodeModel(c.models?.judge),
        fallback: BotForm.encodeModel(c.models?.fallback),
      },
    };
  }

  /** Cache settings as form text; a bot saved before the cache existed gets the server defaults. */
  static cacheDraft(cache: BotCacheSettings | undefined): BotDraft["cache"] {
    const c = { ...CACHE_DEFAULTS, ...cache };
    return { enabled: c.enabled, similarity_threshold: String(c.similarity_threshold), ttl_hours: String(c.ttl_hours), max_entries: String(c.max_entries) };
  }

  /** The draft a new bot starts from: the server's defaults and no name. */
  static blank(): BotDraft {
    const config = structuredClone(CONFIG_DEFAULTS);
    return BotForm.fromBot({ id: "", public_id: "", name: "", enabled: true, allowed_origins: [], config });
  }

  static isOrigin(value: string): boolean {
    if (value.length > 253) return false;
    if (/^http:\/\/localhost(:\d{1,5})?$/i.test(value)) return true;
    return /^https:\/\/(\*\.)?[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*(:\d{1,5})?$/i.test(value);
  }

  static isColor(value: unknown): value is string {
    return typeof value === "string" && /^#[0-9a-fA-F]{6}$/.test(value);
  }

  static isHttpUrl(value: string): boolean {
    try {
      const u = new URL(value);
      return (u.protocol === "https:" || u.protocol === "http:") && value.length <= 2000;
    } catch {
      return false;
    }
  }

  static isRegex(value: string): boolean {
    try {
      new RegExp(value);
      return value.length <= 500;
    } catch {
      return false;
    }
  }

  /** Length in characters (code points), the way the server counts. */
  static chars(value: string): number {
    return Array.from(value).length;
  }

  /** Checks one single-line text the way the server does: trim, no control characters, then the cap. */
  static lineError(value: unknown, max: number, required = false): string | undefined {
    if (typeof value !== "string") return "Enter text.";
    const text = value.trim();
    if (required && text === "") return "Enter some text or remove it.";
    if (!ONE_LINE.test(text)) return "Keep it on one line, without tabs or control characters.";
    if (BotForm.chars(text) > max) return `At most ${max} characters.`;
    return undefined;
  }

  /** Checks one whole number against its range; NaN, decimals and non-numbers fail. */
  static rangeError(value: unknown, range: Range): string | undefined {
    return typeof value === "number" && Number.isInteger(value) && value >= range.min && value <= range.max
      ? undefined
      : `Whole number ${range.min} to ${range.max}.`;
  }

  private static textError(value: unknown, max: number): string | undefined {
    if (typeof value !== "string") return "Enter text.";
    return BotForm.chars(value) > max ? `At most ${max} characters.` : undefined;
  }

  /** Checks the look the way core BotLook does. Keys are "look.<section>.<field>". */
  static validateLook(look: BotLook, e: FormErrors): void {
    if (typeof look.title !== "string" || !look.title.trim()) e["look.title"] = "A title is required.";
    else if (BotForm.chars(look.title) > 200) e["look.title"] = "At most 200 characters.";
    for (const [key, max] of [["placeholder", 200], ["privacy_notice", 1000], ["greeting", 1000]] as const) {
      const err = BotForm.textError(look[key], max);
      if (err) e[`look.${key}`] = err;
    }
    const colors = isPlain(look.colors) ? look.colors : ({} as Partial<BotLook["colors"]>);
    for (const key of ["accent", "background", "text"] as const) {
      if (!BotForm.isColor(colors[key])) e[`look.colors.${key}`] = "Use #rrggbb, for example #3341D6.";
    }
    for (const key of OPTIONAL_COLORS) {
      const v = colors[key];
      if (v !== null && v !== undefined && !BotForm.isColor(v)) e[`look.colors.${key}`] = "Use #rrggbb, or reset it to derived.";
    }
    const choice = (key: string, value: unknown, allowed: readonly string[]) => {
      if (!allowed.includes(value as string)) e[key] = "Pick one of the options.";
    };
    choice("look.bubble_position", look.bubble_position, LOOK_CHOICES.bubble_position);
    choice("look.theme", look.theme, LOOK_CHOICES.theme);
    choice("look.typography.font", look.typography?.font, LOOK_CHOICES.font);
    choice("look.shape.message_style", look.shape?.message_style, LOOK_CHOICES.message_style);
    choice("look.shape.density", look.shape?.density, LOOK_CHOICES.density);
    choice("look.shape.shadow", look.shape?.shadow, LOOK_CHOICES.shadow);
    choice("look.header.style", look.header?.style, LOOK_CHOICES.header_style);
    choice("look.launcher.shape", look.launcher?.shape, LOOK_CHOICES.launcher_shape);
    choice("look.launcher.icon", look.launcher?.icon, LOOK_CHOICES.launcher_icon);
    if (typeof look.header?.show_avatar !== "boolean") e["look.header.show_avatar"] = "Turn it on or off.";
    for (const [section, fields] of Object.entries(LOOK_RANGES)) {
      const values = (look as unknown as Record<string, Plain | undefined>)[section] ?? {};
      for (const [field, range] of Object.entries(fields as Record<string, Range>)) {
        const err = BotForm.rangeError(values[field], range);
        if (err) e[`look.${section}.${field}`] = err;
      }
    }
    for (const [section, fields] of Object.entries(LOOK_LINES)) {
      const values = (look as unknown as Record<string, Plain | undefined>)[section] ?? {};
      for (const [field, max] of Object.entries(fields as Record<string, number>)) {
        const err = BotForm.lineError(values[field], max);
        if (err) e[`look.${section}.${field}`] = err;
      }
    }
    const starters = Array.isArray(look.starter_questions) ? look.starter_questions : [];
    if (starters.length > BotForm.maxStarters) e["look.starter_questions"] = `At most ${BotForm.maxStarters} questions.`;
    starters.forEach((q, i) => {
      const err = BotForm.lineError(q, 80, true);
      if (err) e[`look.starter_questions.${i}`] = err;
    });
  }

  static validate(draft: BotDraft): FormErrors {
    const e: FormErrors = {};
    const name = draft.name.trim();
    if (!name) e.name = "Give the bot a name.";
    else if (BotForm.chars(name) > 120) e.name = "At most 120 characters.";

    const origins = Format.lines(draft.allowedOrigins);
    if (origins.length > BotForm.maxOrigins) e.allowedOrigins = `At most ${BotForm.maxOrigins} origins.`;
    else {
      const bad = origins.find((o) => !BotForm.isOrigin(o));
      if (bad) e.allowedOrigins = `"${Format.truncate(bad, 40)}" is not an https origin such as https://www.example.com or https://*.example.com.`;
    }
    if (BotForm.chars(draft.persona) > 2000) e.persona = "At most 2000 characters.";
    if (BotForm.chars(draft.purpose) > 4000) e.purpose = "At most 4000 characters.";
    if (BotForm.chars(draft.instructions) > BotForm.maxInstructions) e.instructions = "At most 8000 characters.";
    for (const [key, text] of [
      ["restrictedTopics", draft.restrictedTopics],
      ["restrictedPatterns", draft.restrictedPatterns],
      ["extraInjectionPatterns", draft.extraInjectionPatterns],
    ] as const) {
      if (Format.lines(text).length > BotForm.maxListItems) e[key] = "At most 100 lines.";
    }
    for (const [key, text] of [
      ["restrictedPatterns", draft.restrictedPatterns],
      ["extraInjectionPatterns", draft.extraInjectionPatterns],
    ] as const) {
      const bad = Format.lines(text).find((p) => !BotForm.isRegex(p));
      if (bad && !e[key]) e[key] = `"${Format.truncate(bad, 40)}" is not a valid pattern.`;
    }
    for (const key of ["greeting", "refusal", "deflection", "not_in_knowledge", "unavailable"] as const) {
      if (BotForm.chars(draft.messages[key]) > 1000) e[`messages.${key}`] = "At most 1000 characters.";
    }
    draft.ctaLinks.forEach((l, i) => {
      const label = l.label.trim();
      if (!label) e[`cta.${i}.label`] = "Label is required.";
      else if (BotForm.chars(label) > 60) e[`cta.${i}.label`] = "At most 60 characters.";
      if (!CTA_URL.test(l.url.trim()) || l.url.trim().length > 2000) e[`cta.${i}.url`] = "Use an https:// link or a mailto: address.";
    });
    if (draft.ctaLinks.length > BotForm.maxCtaLinks) e.cta = `At most ${BotForm.maxCtaLinks} links.`;
    if (BotForm.chars(draft.contact) > 200) e.contact = "At most 200 characters.";
    BotForm.validateLook(draft.look, e);
    for (const [key, range] of Object.entries(LIMIT_RANGES)) {
      const text = draft.limits[key as keyof BotConfig["limits"]];
      const n = Number(text);
      if (text.trim() === "" || !Number.isInteger(n) || n < range.min || n > range.max) e[`limits.${key}`] = `Whole number ${range.min} to ${range.max}.`;
    }
    const cap = draft.limits.daily_spend_cap_usd.trim();
    if (!/^\d{1,6}(\.\d{1,6})?$/.test(cap) || Number(cap) <= 0) e["limits.daily_spend_cap_usd"] = "An amount above 0, such as 2.00.";
    for (const [key, range] of Object.entries(CACHE_RANGES)) {
      const text = draft.cache[key as keyof typeof CACHE_RANGES].trim();
      const n = Number(text);
      const whole = key !== "similarity_threshold";
      if (text === "" || !Number.isFinite(n) || (whole && !Number.isInteger(n)) || n < range.min || n > range.max) {
        e[`cache.${key}`] = whole ? `Whole number ${range.min} to ${range.max}.` : `A number from ${range.min} to ${range.max}, such as 0.95.`;
      }
    }
    draft.scoreWeights.forEach((w, i) => {
      const n = Number(w.value);
      if (!w.key.trim()) e[`weight.${i}.key`] = "Name required.";
      if (w.value.trim() === "" || !Number.isInteger(n) || n < 0 || n > 100) e[`weight.${i}.value`] = "Whole number 0 to 100.";
    });
    const keys = draft.messages.pleasantry.map((p) => p.key.trim());
    if (keys.some((k) => !k)) e.pleasantry = "Every pleasantry needs a name.";
    else if (new Set(keys).size !== keys.length) e.pleasantry = "Pleasantry names must be unique.";
    const picks = [draft.models.answer, draft.models.judge, draft.models.fallback];
    if (picks.slice(0, 2).some(Boolean) && !(draft.models.answer && draft.models.judge)) e.models = "Pick both an answer and a judge model, or neither.";
    else if (picks.some((p) => p && !BotForm.decodeModel(p))) e.models = "Every chosen provider needs a model name.";
    return e;
  }

  /** The whole look, as the server wants it: every section present, one-line texts trimmed. */
  static lookPayload(look: BotLook): BotLook {
    const full = BotForm.normalizeLook(look);
    return {
      ...full,
      header: { ...full.header, subtitle: full.header.subtitle.trim() },
      launcher: { ...full.launcher, label: full.launcher.label.trim(), teaser: full.launcher.teaser.trim() },
      starter_questions: full.starter_questions.map((q) => q.trim()),
    };
  }

  /** Every config section built from the draft. */
  private static config(draft: BotDraft): BotConfig {
    const answer = BotForm.decodeModel(draft.models.answer);
    const judge = BotForm.decodeModel(draft.models.judge);
    const { pleasantry, ...messages } = draft.messages;
    return {
      persona: draft.persona,
      purpose: draft.purpose,
      instructions: draft.instructions,
      diagrams: draft.diagrams,
      restricted_topics: Format.lines(draft.restrictedTopics),
      restricted_patterns: Format.lines(draft.restrictedPatterns),
      extra_injection_patterns: Format.lines(draft.extraInjectionPatterns),
      sales: { cta_links: draft.ctaLinks.map((l) => ({ label: l.label.trim(), url: l.url.trim() })), contact: draft.contact },
      look: BotForm.lookPayload(draft.look),
      limits: {
        max_message_chars: Number(draft.limits.max_message_chars),
        messages_per_session: Number(draft.limits.messages_per_session),
        bot_messages_per_minute: Number(draft.limits.bot_messages_per_minute),
        daily_spend_cap_usd: Number(draft.limits.daily_spend_cap_usd).toFixed(2),
        history_turns: Number(draft.limits.history_turns),
        max_output_tokens: Number(draft.limits.max_output_tokens),
        answer_timeout_s: Number(draft.limits.answer_timeout_s),
      },
      cache: {
        enabled: draft.cache.enabled,
        similarity_threshold: Number(draft.cache.similarity_threshold),
        ttl_hours: Number(draft.cache.ttl_hours),
        max_entries: Number(draft.cache.max_entries),
      },
      messages: { ...messages, pleasantry_replies: Object.fromEntries(pleasantry.map((p) => [p.key.trim(), p.text])) },
      score_weights: Object.fromEntries(draft.scoreWeights.map((w) => [w.key.trim(), Number(w.value)])),
      models: answer && judge ? { answer, judge, fallback: BotForm.decodeModel(draft.models.fallback) } : null,
    };
  }

  /** Builds the PATCH body. Call only after validate() came back empty. Sections are always sent whole. */
  static toPatch(draft: BotDraft): { name: string; enabled: boolean; allowed_origins: string[]; config: Partial<BotConfig> } {
    return { name: draft.name.trim(), enabled: draft.enabled, allowed_origins: Format.lines(draft.allowedOrigins), config: BotForm.config(draft) };
  }

  /**
   * Builds the POST body for a new bot. Only sections that differ from a blank bot are sent,
   * so untouched ones (limits in particular) take the install's own defaults.
   */
  static toCreate(draft: BotDraft): { name: string; allowed_origins: string[]; config: Partial<BotConfig> } {
    const mine = BotForm.config(draft);
    const base = BotForm.config(BotForm.blank());
    const config = Object.fromEntries(
      Object.entries(mine).filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(base[key as keyof BotConfig])),
    ) as Partial<BotConfig>;
    return { name: draft.name.trim(), allowed_origins: Format.lines(draft.allowedOrigins), config };
  }

  /** Turns the server's 422 field paths ("body.config.look.panel.width") into the form's error keys. */
  static fromApiErrors(fields: readonly FieldError[]): FormErrors {
    const e: FormErrors = {};
    for (const f of fields) {
      const path = String(f.path ?? "").replace(/^body\.?/, "");
      let key = "_form";
      if (/^name(\.|$)/.test(path)) key = "name";
      else if (/^enabled(\.|$)/.test(path)) key = "enabled";
      else if (/^allowed_origins(\.|$)/.test(path)) key = "allowedOrigins";
      else if (path.startsWith("config.")) {
        const rest = path.slice("config.".length);
        const hit = SERVER_PATHS.find(([re]) => re.test(rest));
        if (hit) key = hit[1](rest.match(hit[0])!);
      }
      const message = String(f.message ?? "Not valid.");
      e[key] = e[key] ? `${e[key]} ${message}` : message;
    }
    return e;
  }

  /** The step an error key belongs to. Unknown keys land on the review step, which lists every error. */
  static stepOf(key: string): BotStepKey {
    const hit = STEP_PREFIXES.find(([prefix]) => key === prefix || key.startsWith(`${prefix}.`));
    return hit ? hit[1] : "review";
  }

  /** Step keys that have at least one error. */
  static stepsWithErrors(errors: FormErrors): Set<BotStepKey> {
    return new Set(Object.keys(errors).map(BotForm.stepOf));
  }

  /** Readable name for a draft path or error key, e.g. "look.launcher.size" -> "Launcher size". */
  static label(key: string): string {
    if (LABELS[key]) return LABELS[key]!;
    const words = key
      .replace(/^look\.(colors|typography|shape)\./, "")
      .replace(/^look\./, "")
      .replace(/^(messages|limits)\./, "")
      .split(".")
      .filter((p) => !/^\d+$/.test(p))
      .join(" ")
      .replace(/_/g, " ")
      .replace(/([a-z])([A-Z])/g, "$1 $2")
      .toLowerCase();
    return words.charAt(0).toUpperCase() + words.slice(1);
  }

  /** Flattens a draft into comparable leaves: look fields one by one, other lists as one value each. */
  private static leaves(draft: BotDraft): Map<string, string> {
    const out = new Map<string, string>();
    const put = (key: string, value: unknown) => out.set(key, typeof value === "string" ? value : JSON.stringify(value) ?? "");
    for (const [key, value] of Object.entries(draft)) {
      if (key === "look" || key === "messages" || key === "limits" || key === "cache") {
        for (const [k, v] of Object.entries(value as Plain)) {
          if (key === "look" && isPlain(v)) for (const [f, x] of Object.entries(v)) put(`look.${k}.${f}`, x);
          else put(`${key}.${k}`, v);
        }
      } else put(key, value);
    }
    return out;
  }

  /** What differs between the saved bot and the draft, in step order, for the review step. */
  static changes(base: BotDraft, draft: BotDraft): { key: string; step: BotStepKey; label: string; before: string; after: string }[] {
    const a = BotForm.leaves(base);
    const b = BotForm.leaves(draft);
    const order = BOT_STEPS.map((s) => s.key as BotStepKey);
    return [...b.entries()]
      .filter(([key, value]) => a.get(key) !== value)
      .map(([key, after]) => ({ key, step: BotForm.stepOf(BotForm.errorKeyOf(key)), label: BotForm.label(key), before: a.get(key) ?? "", after }))
      .sort((x, y) => order.indexOf(x.step) - order.indexOf(y.step));
  }

  // Draft paths that are not error keys themselves.
  private static errorKeyOf(path: string): string {
    if (path === "ctaLinks") return "cta";
    if (path === "messages.pleasantry") return "pleasantry";
    return path;
  }

  /** True when the draft would save something different from the base. */
  static isDirty(base: BotDraft, draft: BotDraft): boolean {
    return BotForm.changes(base, draft).length > 0;
  }
}
