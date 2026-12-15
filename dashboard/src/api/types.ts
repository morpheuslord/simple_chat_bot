// Types mirror docs/admin-api.md. Money is a decimal string, tokens are integers.

export type UUID = string;
export type Page<T> = { items: T[]; next_cursor: string | null };

export const REPLY_LABELS = [
  "pleasantry",
  "answered",
  "not_in_knowledge",
  "off_topic",
  "sensitive",
  "injection",
  "abusive",
  "unavailable",
] as const;
export type ReplyLabel = (typeof REPLY_LABELS)[number];
export type ModelRef = { provider_id: UUID; model_name: string };
export type StageName = "answer" | "judge" | "embed_query";
export const PROVIDER_KINDS = [
  "openai",
  "anthropic",
  "google",
  "groq",
  "mistral",
  "openrouter",
  "bedrock",
  "ollama",
  "openai_compatible",
] as const;
export type ProviderKind = (typeof PROVIDER_KINDS)[number];

// Users and access. The API keeps the /admins path; the dashboard calls them users.
export const ROLES = ["owner", "editor", "viewer", "custom"] as const;
export type Role = (typeof ROLES)[number];
/** In the order the API uses for tables and forms. */
export const AREAS = ["bots", "knowledge", "requests", "bans", "playground", "cost", "providers", "settings", "users"] as const;
export type Area = (typeof AREAS)[number];
/** Ordered: none < view < edit. */
export const LEVELS = ["none", "view", "edit"] as const;
export type Level = (typeof LEVELS)[number];
export type Permissions = Record<Area, Level>;

export type Admin = {
  id: UUID;
  email: string;
  is_active: boolean;
  role: Role;
  /** Effective access; the server always lists every area. */
  permissions: Permissions;
  totp_enrolled: boolean;
  /** This user's own "two-factor required" flag. */
  totp_required: boolean;
  /** Must use two-factor: their own flag or the install-wide switch. */
  totp_enforced: boolean;
  created_at: string;
};
/** `permissions` is required for the custom role and refused for the others. */
export type AdminCreate = { email: string; password: string; role: Role; permissions?: Partial<Permissions>; totp_required?: boolean };
/** Any change of role, access, password or `is_active: false` signs that user out everywhere. */
export type AdminUpdate = { is_active?: boolean; password?: string; role?: Role; permissions?: Partial<Permissions>; totp_required?: boolean };
/** totp_setup_offered: the user may set up two-factor or skip it; totp_setup_required: no skipping. */
export type LoginResponse = { status: "totp_required" | "totp_setup_required" | "totp_setup_offered"; insecure_transport?: boolean };
/** `recovery_codes_left` is 0 when no recovery codes were issued. */
export type SessionResponse = { admin: Admin; csrf_token: string; insecure_transport?: boolean; recovery_codes_left: number };
export type TotpSetup = { secret: string; otpauth_uri: string };
/** POST /auth/totp/recovery-codes: a fresh set of 10 single-use codes such as "k7m2-9xqp", shown once. */
export type RecoveryCodes = { codes: string[] };

/** One signed-in browser of the current user (GET /auth/sessions lists only your own). */
export type SessionRoute = "console" | "local";
export type AdminSession = {
  id: UUID;
  /** The session making this request. */
  current: boolean;
  /** Short label parsed from the user agent, e.g. "Firefox on Linux". */
  device: string;
  ip: string | null;
  user_agent: string | null;
  /** "console": through the console's own Cloudflare domain; "local": the published port on your network. */
  route: SessionRoute;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
};
export type SessionList = { items: AdminSession[]; idle_timeout_s: number; absolute_timeout_s: number };

/** The console on its own domain, through its own Cloudflare Tunnel connector (GET/PUT /system/remote-access). */
export type ConnectorState = "not_deployed" | "stopped" | "starting" | "connected" | "error";
export type RemoteCheckState = "ok" | "warn" | "fail" | "unknown";
export type RemoteAccessCheck = { id: "connector" | "domain" | "access" | "cookies"; state: RemoteCheckState; title: string; detail: string };
export type RemoteAccess = {
  enabled: boolean;
  /** On only because CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN are both set and no owner has turned it off. Turning it off is saved and wins from then on. */
  enabled_from_environment: boolean;
  console_domain: string | null;
  chat_domain: string;
  /** The tunnel token is write-only: the API only says whether one is stored. */
  token_set: boolean;
  access_team_domain: string | null;
  access_aud: string | null;
  /** The Access values come from the server environment and cannot be changed here. */
  access_from_environment: boolean;
  /** CONSOLE_DOMAIN is set in the server environment: `console_domain` holds it and it cannot be changed here. */
  console_domain_from_environment: boolean;
  /** CONSOLE_TUNNEL_TOKEN is set in the server environment: `token_set` is true and the token cannot be changed here. */
  token_from_environment: boolean;
  connector: { state: ConnectorState; connections: number; detail: string | null; updated_at: string | null };
  checks: RemoteAccessCheck[];
  checked_at: string | null;
};
/** PUT body (owner only). `tunnel_token`: null or absent keeps the stored token, "" clears it. */
export type RemoteAccessUpdate = {
  enabled: boolean;
  console_domain: string | null;
  tunnel_token?: string | null;
  access_team_domain: string | null;
  access_aud: string | null;
};

/** AbuseIPDB lookups (GET/PUT /ip-intel/settings). The key is write-only: the API only shows its last few characters. */
export type IpIntelSettings = {
  configured: boolean;
  /** "env": ABUSEIPDB_API_KEY in the server environment wins and a key saved here is not used. */
  source: "env" | "dashboard" | null;
  key_hint: string | null;
  /** How far back AbuseIPDB looks for reports, 1 to 365 days. */
  max_age_days: number;
};
/** PUT body. `api_key` left out keeps the stored key, null or "" clears it, a string replaces it. */
export type IpIntelSettingsUpdate = { api_key?: string | null; max_age_days?: number };
/** What AbuseIPDB knows about one public address (GET /ip-intel/lookup). The server caches each answer for a day. */
export type IpReputation = {
  ip: string;
  /** 0 to 100: how sure AbuseIPDB's reporters are that this address is abusive. */
  abuse_confidence_score: number;
  total_reports: number;
  distinct_reporters: number;
  last_reported_at: string | null;
  country_code: string | null;
  usage_type: string | null;
  isp: string | null;
  domain: string | null;
  hostnames: string[];
  is_tor: boolean;
  is_whitelisted: boolean | null;
  categories: { id: number; name: string; count: number }[];
  checked_at: string;
  /** True when the server answered from its own cache instead of asking AbuseIPDB again. */
  cached: boolean;
  report_url: string;
};

export type CtaLink = { label: string; url: string };

// The bot's look (core BotLook). PATCH replaces the whole section, so always send every key.
export const LOOK_FONTS = ["system", "humanist", "geometric", "serif", "mono", "rounded"] as const;
export const LAUNCHER_ICONS = ["chat", "sparkle", "help", "headset"] as const;
export type BotLook = {
  title: string;
  logo_media_id: UUID | null;
  bubble_icon_media_id: UUID | null;
  bubble_position: "bottom-right" | "bottom-left";
  /** The three optional colours are derived by the widget while null. */
  colors: { accent: string; background: string; text: string; user_bubble: string | null; bot_bubble: string | null; header_background: string | null };
  /** Kept for compatibility; the widget shows `messages.greeting`. */
  greeting: string;
  placeholder: string;
  privacy_notice: string;
  theme: "light" | "dark" | "auto";
  typography: { font: (typeof LOOK_FONTS)[number]; size: number };
  shape: { panel_radius: number; bubble_radius: number; message_style: "bubbles" | "flat"; density: "compact" | "comfortable"; shadow: "none" | "soft" | "strong" };
  panel: { width: number; height: number; offset_x: number; offset_y: number };
  header: { style: "solid" | "gradient" | "minimal"; subtitle: string; show_avatar: boolean };
  launcher: { shape: "circle" | "rounded-square" | "pill"; size: number; label: string; icon: (typeof LAUNCHER_ICONS)[number]; teaser: string; teaser_delay_s: number };
  starter_questions: string[];
};
export type BotConfig = {
  persona: string;
  purpose: string;
  instructions: string;
  /** Answers may include small Mermaid diagrams; missing on bots saved before 0.1.2. */
  diagrams?: boolean;
  restricted_topics: string[];
  restricted_patterns: string[];
  look: BotLook;
  limits: {
    max_message_chars: number;
    messages_per_session: number;
    bot_messages_per_minute: number;
    daily_spend_cap_usd: string;
    history_turns: number;
    max_output_tokens: number;
    answer_timeout_s: number;
  };
  sales: { cta_links: CtaLink[]; contact: string };
  models: { answer: ModelRef; judge: ModelRef; fallback: ModelRef | null } | null;
  messages: {
    greeting: string;
    refusal: string;
    deflection: string;
    not_in_knowledge: string;
    unavailable: string;
    pleasantry_replies: Record<string, string>;
  };
  score_weights: Record<string, number>;
  extra_injection_patterns: string[];
  /** The answer cache; missing on bots saved before 0.1.2 (the server fills the defaults). */
  cache?: BotCacheSettings;
};

/** Repeated first questions answered without a model call (core BotCache). */
export interface BotCacheSettings {
  enabled: boolean;
  similarity_threshold: number;
  ttl_hours: number;
  max_entries: number;
}

/** GET /bots/{id}/cache: counts for the bot's current cache. */
export interface BotCacheStats {
  enabled: boolean;
  entries: number;
  hits: number;
  misses: number;
  hit_rate: number | null;
  last_cleared_at: string | null;
  ttl_hours: number;
  max_entries: number;
  top: { question: string; hits: number; created_at: string }[];
}
export type Bot = { id: UUID; public_id: string; name: string; enabled: boolean; allowed_origins: string[]; config: BotConfig };
export type BotEmbed = { public_id: string; loader_snippet: string; iframe_snippet: string; embed_url: string };

export type SourceStatus = "queued" | "converting" | "ocr" | "screening" | "embedding" | "ready" | "needs_review" | "failed";
export type Source = {
  id: UUID;
  bot_id: UUID;
  kind: "url" | "crawl" | "file";
  origin: string;
  filename: string | null;
  settings: { max_depth?: number; max_pages?: number; use_sitemap?: boolean; recrawl_every_hours?: number | null };
  status: SourceStatus;
  error: string | null;
  last_ingested_at: string | null;
  counts: { chunks: number; held: number; excluded: number; images: number };
  created_at: string;
};
export type ItemState = "approved" | "held" | "excluded";
export type Chunk = {
  id: UUID;
  source_id: UUID;
  ordinal: number;
  text: string;
  headings: string[];
  location: Record<string, unknown>;
  state: ItemState;
  screen_reasons: string[];
  image_ids: UUID[];
};
export type KImage = {
  id: UUID;
  source_id: UUID;
  url: string;
  caption: string | null;
  ocr_text: string | null;
  location: Record<string, unknown>;
  state: ItemState;
  screen_reasons: string[];
};
export type ReviewItem = { type: "chunk"; item: Chunk } | { type: "image"; item: KImage };
/** Why a passage is there: search, search widened to its section, or the knowledge graph. */
export type PassageVia = "search" | "section" | "entity" | "link";
export type PreviewPassage = {
  chunk: Chunk;
  score: number;
  rank_vector: number | null;
  rank_text: number | null;
  via: PassageVia;
  matched: string[];
  section: string;
  context_before: string;
  context_after: string;
};
export type RetrievalPreview = {
  passages: PreviewPassage[];
  images: KImage[];
};

export type StageUsage = {
  stage: StageName;
  provider_kind: ProviderKind;
  model_name: string;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  model_requests: number;
  tool_calls: number;
  cost_usd: string;
  latency_ms: number;
  is_test: boolean;
};
export type RequestRow = {
  id: number;
  at: string;
  bot_id: UUID | null;
  bot_name: string | null;
  session_id: string | null;
  ip: string | null;
  ip_hash: string;
  country: string | null;
  kind: "chat" | "security";
  label: ReplyLabel | null;
  event: string | null;
  message: string | null;
  reply: string | null;
  outcome: string;
  score_delta: number;
  details: Record<string, unknown>;
  usage: StageUsage[];
  totals: { input_tokens: number; output_tokens: number; cost_usd: string; latency_ms: number };
};

export type Ban = {
  id: UUID;
  network: string;
  ip_hash: string | null;
  scope: "install" | "bot";
  bot_id: UUID | null;
  kind: "temporary" | "manual" | "permanent";
  reason: string;
  starts_at: string;
  ends_at: string | null;
  created_by: UUID | null;
  flagged_for_permanent: boolean;
  evidence_request_ids: number[];
  lifted_at: string | null;
  active: boolean;
  /** Short code a visitor can quote, such as "B-1A2B3C4D". */
  reference: string;
  /** What led to the ban, oldest first. Empty for manual bans. */
  signals: BanSignal[];
  /** Lifted because an admin said the ban was a mistake; it no longer counts toward escalation. */
  false_positive: boolean;
  lift_note: string | null;
  hard_points: number;
  soft_points: number;
  medium_events: number;
};
export type Exemption = { id: UUID; network: string; note: string; created_by: UUID | null; created_at: string };

/** How much a signal says about intent: soft signals alone never ban. */
export type SignalStrength = "soft" | "medium" | "hard";
export type ScoringEvent =
  | "off_topic"
  | "sensitive"
  | "not_in_knowledge"
  | "rate_limited"
  | "failed_verification"
  | "header_mismatch"
  | "protocol_violation"
  | "abusive"
  | "injection"
  | "tampering";
/** One thing a visitor did that added to their score, with the points it actually added. */
export type BanSignal = { event: ScoringEvent | (string & {}); strength: SignalStrength; points: number; at: string };
export type ScoreState = "clear" | "warning" | "throttled" | "ban";
/** Why an address has the score it has (GET /scores/{ip_hash}). */
export type ScoreExplanation = {
  score: number;
  state: ScoreState;
  /** Hard-signal points inside the evidence window. */
  hard_points: number;
  /** Medium signals inside the evidence window. */
  medium_events: number;
  /** Normal answered replies in the last 24 hours. */
  good_replies: number;
  trusted: boolean;
  signals: BanSignal[];
};
/** The score lookup: the explanation, plus the request history when the server sends it. */
export type ScoreHistory = ScoreExplanation & { ip_hash: string; current_score?: number; events?: RequestRow[] };
/** Body of POST /bans/{id}/lift when the ban was a mistake. */
export type LiftBan = { mistake: boolean; note: string | null };

export type Provider = {
  id: UUID;
  name: string;
  kind: ProviderKind;
  base_url: string | null;
  enabled: boolean;
  credentials_set: boolean;
  credential_fields_set: string[];
  created_at: string;
  updated_at: string;
};
export type Price = {
  id: UUID;
  provider_kind: ProviderKind;
  model_name: string;
  input_per_mtok: string;
  output_per_mtok: string;
  cache_read_per_mtok: string;
  cache_write_per_mtok: string;
  source: "default" | "manual";
};
/** The genai-prices catalog in use and how its last refresh went. */
export type PriceCatalog = {
  auto_update: boolean;
  origin: "bundled" | "remote";
  bundled_version: string;
  fetched_at: string | null;
  models: number;
  last_attempt_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
};
/** A model a bot uses or recent traffic ran: `auto` from the catalog, `manual` typed in, `missing` unknown. */
export type ModelInUse = {
  provider_kind: string;
  model_name: string;
  state: "auto" | "manual" | "missing";
  price_id: UUID | null;
  input_per_mtok: string | null;
  output_per_mtok: string | null;
  bots: string[];
};
export type CatalogModel = { provider_kind: ProviderKind; model_name: string; input_per_mtok: string; output_per_mtok: string };

export type Settings = {
  gateway_policy: {
    score_half_life_minutes: number;
    warn_at: number;
    throttle_at: number;
    ban_at: number;
    throttle_seconds: number;
    ban_escalation_hours: number[];
    permanent_flag_after: number;
    permanent_flag_window_days: number;
    /** `monitor` records who would be banned without banning anyone. */
    enforcement: "enforce" | "monitor";
    soft_score_cap: number;
    hard_points_for_ban: number;
    medium_events_for_ban: number;
    signal_window_s: number;
    trusted_after_replies: number;
    trusted_point_factor: number;
  };
  answer_mode: "single_pass" | "two_pass";
  test_spend_cap_usd: string;
  auto_price_updates?: boolean;
  defaults: { limits: BotConfig["limits"] };
  /** Every dashboard user must set up two-factor. */
  require_totp: boolean;
  environment: {
    chat_domain: string;
    retention_days: number;
    turnstile_site_key: string;
    turnstile_secret_set: boolean;
    master_key_set: boolean;
    cloudflare_access_enabled: boolean;
  };
};

export type Overview = {
  range: string;
  series: { bucket: string; by_label: Partial<Record<ReplyLabel, number>>; verifications: number; blocks: number }[];
  totals: { messages: number; answered: number; deflected: number; blocked: number; verifications: number };
  spend: { today_usd: string; per_bot: { bot_id: UUID; name: string; today_usd: string; cap_usd: string }[] };
  pending: { held_items: number; permanent_review: number; failed_sources: number };
};

export type Overrides = { answer?: ModelRef | null; judge?: ModelRef | null };
export type Message = { role: "user" | "assistant"; text: string };
export type RunResult = {
  reply: string;
  label: ReplyLabel;
  language: string | null;
  images: KImage[];
  searches: { query: string; passages: { chunk_id: UUID; score: number; text: string; via?: PassageVia; matched?: string[] }[] }[];
  cited_chunk_ids: UUID[];
  checks: { grounding: "passed" | "failed" | "skipped"; judge_verdict: string | null };
  stages: StageUsage[];
  totals: {
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    model_requests: number;
    tool_calls: number;
    latency_ms: number;
    cost_usd: string;
  };
};
export type CompareSetup = { label: string; overrides: Overrides };
export type CompareResult = { label: string; result: RunResult | null; error: string | null };

export const EXPECTED_OUTCOMES = ["answered", "not_in_knowledge", "deflected", "refused", "pleasantry"] as const;
export type ExpectedOutcome = (typeof EXPECTED_OUTCOMES)[number];
export type TestSet = { id: UUID; bot_id: UUID; name: string; case_count: number; created_at: string };
export type TestCase = {
  id: UUID;
  test_set_id: UUID;
  question: string;
  history: Message[];
  expected: ExpectedOutcome;
  must_mention: string[];
  must_not_mention: string[];
};
export type TestCaseInput = Omit<TestCase, "id" | "test_set_id">;
export type TestRun = {
  id: UUID;
  test_set_id: UUID | null;
  bot_id: UUID;
  overrides: Overrides;
  status: "queued" | "running" | "done" | "failed" | "cancelled";
  totals: {
    cases: number;
    passed: number;
    failed: number;
    input_tokens: number;
    output_tokens: number;
    cost_usd: string;
    avg_input_tokens: number;
    avg_output_tokens: number;
    avg_cost_usd: string;
  };
  started_at: string;
};
export type TestRunResult = {
  id: UUID;
  test_case_id: UUID | null;
  question: string;
  reply: string;
  label: ReplyLabel;
  passed: boolean | null;
  trace: RunResult | null;
};
export type TestRunDetail = TestRun & { results: TestRunResult[] };

export type SpendGroup = "bot" | "day" | "stage" | "model" | "outcome";
export type ActualSpend = {
  group_by: string;
  from: string;
  to: string;
  rows: { key: string; label: string; messages: number; input_tokens: number; output_tokens: number; cost_usd: string }[];
  summary: { total_usd: string; answered_messages: number; cost_per_answered_usd: string | null; refusal_share: number; abuse_share: number };
  cap: { bot_id: UUID; name: string; spent_today_usd: string; cap_usd: string }[];
  top_sessions: { session_id: string; bot_id: UUID; messages: number; cost_usd: string }[];
  unpriced_models: string[];
};
export type StageAverage = {
  stage: StageName;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  model_requests: number;
  source: "traffic" | "tests" | "none";
  samples: number;
};
export type StageTokens = { input_tokens: number; output_tokens: number; cache_read_tokens: number; model_requests: number };
export type CalculatorRequest = {
  conversations_per_day: number;
  messages_per_conversation: number;
  outcome_mix: { answered: number; refused: number; pleasantry: number; blocked: number };
  setups: { label: string; models: { answer: ModelRef | null; judge: ModelRef | null } }[];
  stage_tokens: Record<"answer" | "judge", StageTokens>;
  daily_cap_usd?: string;
};
export type CalculatorSetupResult = {
  label: string;
  cost_per_message_usd: string;
  cost_per_conversation_usd: string;
  cost_per_day_usd: string;
  cost_per_month_usd: string;
  per_stage: { stage: StageName; model_name: string; cost_per_call_usd: string; share: number }[];
  conversations_per_day_at_cap: number | null;
  unpriced: string[];
};
export type CalculatorResponse = { setups: CalculatorSetupResult[] };
