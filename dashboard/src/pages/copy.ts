import type { Ban, ExpectedOutcome, ItemState, ProviderKind, SourceStatus, SpendGroup, TestRun } from "../api/types";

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
