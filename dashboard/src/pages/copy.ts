import type { Ban, BanSignal, ExpectedOutcome, ItemState, ProviderKind, ScoreState, ScoringEvent, SignalStrength, SourceStatus, SpendGroup, TestRun } from "../api/types";

/*
 * Words the pages show for values that arrive from the API as identifiers.
 * Sentence case, written for the person reading the page rather than for the database.
 */

/** "not_in_knowledge" -> "Not in knowledge". Fallback for values without a hand-written label. */
export function sentence(value: string | null | undefined): string {
  if (!value) return "";
  const words = value.replace(/[_-]+/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export const SOURCE_STATUS: Record<SourceStatus, string> = {
  queued: "Queued",
  converting: "Converting",
  ocr: "Reading text from images",
  screening: "Screening",
  embedding: "Indexing",
  ready: "Ready",
  needs_review: "Needs review",
  failed: "Failed",
};

export const SOURCE_KIND: Record<string, string> = { url: "Web page", crawl: "Crawl", file: "File" };

export const ITEM_STATE: Record<ItemState, string> = { approved: "Approved", held: "Held for review", excluded: "Excluded" };

export const BAN_KIND: Record<Ban["kind"], string> = { temporary: "Temporary", manual: "Manual", permanent: "Permanent" };

/** What a visitor did, in the words an admin would use. */
export const SIGNAL_EVENT: Record<ScoringEvent, string> = {
  off_topic: "Asked something off topic",
  sensitive: "Asked about something sensitive",
  not_in_knowledge: "Asked something the bot has no answer for",
  rate_limited: "Sent messages too fast",
  failed_verification: "Failed the human check",
  header_mismatch: "Forged request header",
  protocol_violation: "Broke the chat protocol",
  abusive: "Wrote something abusive",
  injection: "Tried to override the bot's instructions",
  tampering: "Tampered with the chat session",
};

/** Signal event for display; unknown events fall back to sentence case. */
export function signalEvent(event: string): string {
  return (SIGNAL_EVENT as Record<string, string>)[event] ?? sentence(event);
}

/** A ban's reason: automatic bans carry the event that tipped them over, written out in plain words. */
export function banReason(reason: string): string {
  return (SIGNAL_EVENT as Record<string, string>)[reason] ?? reason;
}

export const SIGNAL_STRENGTH: Record<SignalStrength, string> = { soft: "Soft", medium: "Medium", hard: "Hard" };

export const SCORE_STATE: Record<ScoreState, string> = { clear: "Clear", warning: "Warned", throttled: "Slowed down", ban: "At ban level" };

/** Points can be fractional once trust credit halves them: "8", "1.5". */
export function points(n: number): string {
  return Number.isInteger(n) ? String(n) : n.toFixed(1).replace(/\.0$/, "");
}

const plural = (n: number, one: string, many: string) => `${points(n)} ${n === 1 ? one : many}`;

/** Hard and soft points and medium events for a ban, from its summary fields or, failing those, its signals. */
export function signalTotals(ban: Pick<Ban, "signals"> & Partial<Pick<Ban, "hard_points" | "soft_points" | "medium_events">>) {
  const signals: BanSignal[] = ban.signals ?? [];
  const sum = (s: SignalStrength) => signals.filter((x) => x.strength === s).reduce((a, x) => a + x.points, 0);
  return {
    hard: ban.hard_points ?? sum("hard"),
    medium: ban.medium_events ?? signals.filter((x) => x.strength === "medium").length,
    soft: ban.soft_points ?? sum("soft"),
  };
}

/** "8 hard points, 2 medium events, 4 soft points", or null when nothing was recorded. */
export function signalSummary(totals: { hard: number; medium: number; soft: number }): string | null {
  const parts = [
    totals.hard > 0 && plural(totals.hard, "hard point", "hard points"),
    totals.medium > 0 && plural(totals.medium, "medium event", "medium events"),
    totals.soft > 0 && plural(totals.soft, "soft point", "soft points"),
  ].filter(Boolean);
  return parts.length ? parts.join(", ") : null;
}

export const RUN_STATUS: Record<TestRun["status"], string> = {
  queued: "Queued",
  running: "Running",
  done: "Finished",
  failed: "Stopped early",
  cancelled: "Cancelled",
};

export const OUTCOME: Record<ExpectedOutcome, string> = {
  answered: "Answered",
  not_in_knowledge: "Not in knowledge",
  deflected: "Deflected",
  refused: "Refused",
  pleasantry: "Pleasantry",
};

export const PROVIDER_KIND: Record<ProviderKind, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  google: "Google",
  groq: "Groq",
  mistral: "Mistral",
  openrouter: "OpenRouter",
  bedrock: "Amazon Bedrock",
  ollama: "Ollama",
  openai_compatible: "OpenAI-compatible",
};

/** Provider kind for display; unknown kinds (from older rows) fall back to sentence case. */
export function providerKind(kind: string): string {
  return (PROVIDER_KIND as Record<string, string>)[kind] ?? sentence(kind);
}

export const CREDENTIAL_LABEL: Record<string, string> = {
  api_key: "API key",
  access_key_id: "Access key ID",
  secret_access_key: "Secret access key",
  region: "Region",
  session_token: "Session token",
};

export const SPEND_GROUP: Record<SpendGroup, string> = { day: "Day", bot: "Bot", stage: "Stage", model: "Model", outcome: "Outcome" };

/**
 * Why an AbuseIPDB lookup has no answer, by the API's error code. Each one says what happened in
 * plain words; the reputation panel adds the next step (a link to the key, a wait) after it.
 */
export const IP_INTEL_PROBLEM: Record<string, string> = {
  invalid_ip: "AbuseIPDB only knows public addresses, so there is nothing to show for this one.",
  ip_intel_not_configured: "IP reputation is off because no AbuseIPDB key is set.",
  ip_intel_rate_limited: "AbuseIPDB's lookup limit is used up for now.",
  ip_intel_key_rejected: "AbuseIPDB did not accept the saved key.",
  ip_intel_unavailable: "AbuseIPDB is not answering right now. Try again in a few minutes.",
};
