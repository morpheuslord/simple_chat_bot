import type { Bot, BotConfig } from "../api/types";
import { Format } from "./format";

export type FormErrors = Record<string, string>;

/** Text-friendly copy of a bot: lists become one item per line. */
export interface BotDraft {
  name: string;
  enabled: boolean;
  allowedOrigins: string;
  persona: string;
  purpose: string;
  instructions: string;
  restrictedTopics: string;
  restrictedPatterns: string;
  extraInjectionPatterns: string;
  ctaLinks: { label: string; url: string }[];
  contact: string;
  look: BotConfig["look"];
  limits: Record<keyof BotConfig["limits"], string>;
  messages: Omit<BotConfig["messages"], "pleasantry_replies"> & { pleasantry: { key: string; text: string }[] };
  scoreWeights: { key: string; value: string }[];
  models: { answer: string; judge: string; fallback: string };
}

const LIMITS = {
  max_message_chars: { min: 1, max: 4000 },
  messages_per_session: { min: 1, max: 1000 },
  bot_messages_per_minute: { min: 1, max: 100000 },
  history_turns: { min: 0, max: 50 },
  max_output_tokens: { min: 16, max: 16000 },
  answer_timeout_s: { min: 1, max: 120 },
} as const;

/** Converts between API bots and form drafts, and validates drafts before they are sent. */
export class BotForm {
  static readonly maxInstructions = 8000;
  static readonly maxListItems = 100;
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

  static fromBot(bot: Bot): BotDraft {
    const c = bot.config;
    return {
      name: bot.name,
      enabled: bot.enabled,
      allowedOrigins: bot.allowed_origins.join("\n"),
      persona: c.persona,
      purpose: c.purpose,
      instructions: c.instructions,
      restrictedTopics: c.restricted_topics.join("\n"),
      restrictedPatterns: c.restricted_patterns.join("\n"),
      extraInjectionPatterns: c.extra_injection_patterns.join("\n"),
      ctaLinks: c.sales.cta_links.map((l) => ({ ...l })),
      contact: c.sales.contact,
      look: { ...c.look, colors: { ...c.look.colors } },
      limits: Object.fromEntries(Object.entries(c.limits).map(([k, v]) => [k, String(v)])) as BotDraft["limits"],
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

  static isOrigin(value: string): boolean {
    if (value.length > 253) return false;
    return /^https:\/\/(\*\.)?[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*(:\d{1,5})?$/i.test(value);
  }

  static isColor(value: string): boolean {
    return /^#[0-9a-fA-F]{6}$/.test(value);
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

  static validate(draft: BotDraft): FormErrors {
    const e: FormErrors = {};
    const name = draft.name.trim();
    if (!name) e.name = "Give the bot a name.";
    else if (name.length > 100) e.name = "At most 100 characters.";

    const origins = Format.lines(draft.allowedOrigins);
    if (origins.length > BotForm.maxListItems) e.allowedOrigins = "At most 100 origins.";
    else {
      const bad = origins.find((o) => !BotForm.isOrigin(o));
      if (bad) e.allowedOrigins = `"${Format.truncate(bad, 40)}" is not an https origin such as https://www.example.com or https://*.example.com.`;
    }
    if (draft.instructions.length > BotForm.maxInstructions) e.instructions = "At most 8000 characters.";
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
    draft.ctaLinks.forEach((l, i) => {
      if (!l.label.trim()) e[`cta.${i}.label`] = "Label is required.";
      if (!BotForm.isHttpUrl(l.url.trim())) e[`cta.${i}.url`] = "Enter a full http(s) link.";
    });
    if (draft.ctaLinks.length > 20) e.cta = "At most 20 links.";
    for (const key of ["accent", "background", "text"] as const) {
      if (!BotForm.isColor(draft.look.colors[key])) e[`color.${key}`] = "Use #rrggbb.";
    }
    if (!draft.look.title.trim()) e.title = "A title is required.";
    for (const [key, range] of Object.entries(LIMITS)) {
      const text = draft.limits[key as keyof BotConfig["limits"]];
      const n = Number(text);
      if (text.trim() === "" || !Number.isInteger(n) || n < range.min || n > range.max) e[`limits.${key}`] = `Whole number ${range.min} to ${range.max}.`;
    }
    const cap = draft.limits.daily_spend_cap_usd.trim();
    if (!/^\d{1,6}(\.\d{1,6})?$/.test(cap) || Number(cap) <= 0) e["limits.daily_spend_cap_usd"] = "An amount above 0, such as 2.00.";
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

  /** Builds the PATCH body. Call only after validate() came back empty. */
  static toPatch(draft: BotDraft): { name: string; enabled: boolean; allowed_origins: string[]; config: Partial<BotConfig> } {
    const answer = BotForm.decodeModel(draft.models.answer);
    const judge = BotForm.decodeModel(draft.models.judge);
    const { pleasantry, ...messages } = draft.messages;
    return {
      name: draft.name.trim(),
      enabled: draft.enabled,
      allowed_origins: Format.lines(draft.allowedOrigins),
      config: {
        persona: draft.persona,
        purpose: draft.purpose,
        instructions: draft.instructions,
        restricted_topics: Format.lines(draft.restrictedTopics),
        restricted_patterns: Format.lines(draft.restrictedPatterns),
        extra_injection_patterns: Format.lines(draft.extraInjectionPatterns),
        sales: { cta_links: draft.ctaLinks.map((l) => ({ label: l.label.trim(), url: l.url.trim() })), contact: draft.contact },
        look: draft.look,
        limits: {
          max_message_chars: Number(draft.limits.max_message_chars),
          messages_per_session: Number(draft.limits.messages_per_session),
          bot_messages_per_minute: Number(draft.limits.bot_messages_per_minute),
          daily_spend_cap_usd: Number(draft.limits.daily_spend_cap_usd).toFixed(2),
          history_turns: Number(draft.limits.history_turns),
          max_output_tokens: Number(draft.limits.max_output_tokens),
          answer_timeout_s: Number(draft.limits.answer_timeout_s),
        },
        messages: { ...messages, pleasantry_replies: Object.fromEntries(pleasantry.map((p) => [p.key.trim(), p.text])) },
        score_weights: Object.fromEntries(draft.scoreWeights.map((w) => [w.key.trim(), Number(w.value)])),
        models: answer && judge ? { answer, judge, fallback: BotForm.decodeModel(draft.models.fallback) } : null,
      },
    };
  }
}
