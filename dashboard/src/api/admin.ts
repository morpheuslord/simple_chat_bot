import type { ApiClient } from "./client";
import type * as T from "./types";

type Query = Record<string, string | number | boolean | null | undefined>;

/** One method per admin API route, so pages never build URLs themselves. */
export class AdminApi {
  constructor(readonly client: ApiClient) {}

  // Auth
  login = (email: string, password: string) =>
    this.client.post<T.LoginResponse>("/auth/login", { email, password }, { skipAuthRedirect: true });
  verifyTotp = async (code: string) => {
    const res = await this.client.post<T.SessionResponse>("/auth/totp/verify", { code }, { skipAuthRedirect: true });
    this.client.setCsrfToken(res.csrf_token);
    return res;
  };
  totpSetup = () => this.client.post<T.TotpSetup>("/auth/totp/setup", undefined, { skipAuthRedirect: true });
  skipTotp = async () => {
    const res = await this.client.post<T.SessionResponse>("/auth/totp/skip", undefined, { skipAuthRedirect: true });
    this.client.setCsrfToken(res.csrf_token);
    return res;
  };
  // Two-factor for the signed-in user. A wrong code is a 401 that does not end the session.
  startEnrolment = () => this.client.post<T.TotpSetup>("/auth/totp/enrol");
  confirmEnrolment = (code: string) => this.client.post<T.SessionResponse>("/auth/totp/enrol/confirm", { code }, { skipAuthRedirect: true });
  disableTotp = (code: string) => this.client.post<T.SessionResponse>("/auth/totp/disable", { code }, { skipAuthRedirect: true });
  me = async () => {
    const res = await this.client.get<T.SessionResponse>("/auth/me", { skipAuthRedirect: true });
    this.client.setCsrfToken(res.csrf_token);
    return res;
  };
  logout = () => this.client.post<void>("/auth/logout");
  changePassword = (current_password: string, new_password: string) =>
    this.client.post<void>("/auth/password", { current_password, new_password });
  /** A fresh set of recovery codes; replaces the old set. A wrong code is a 401 that does not end the session. */
  makeRecoveryCodes = (code: string) => this.client.post<T.RecoveryCodes>("/auth/totp/recovery-codes", { code }, { skipAuthRedirect: true });

  // Your own signed-in devices. Revoking the current one signs you out and clears the cookies.
  sessions = () => this.client.get<T.SessionList>("/auth/sessions");
  revokeSession = (id: string) => this.client.delete<void>(`/auth/sessions/${encodeURIComponent(id)}`);
  revokeOtherSessions = () => this.client.post<{ revoked: number }>("/auth/sessions/revoke-others");

  // Remote access: the console on its own domain through its own Cloudflare Tunnel.
  remoteAccess = () => this.client.get<T.RemoteAccess>("/system/remote-access");
  updateRemoteAccess = (body: T.RemoteAccessUpdate) => this.client.put<T.RemoteAccess>("/system/remote-access", body);
  checkRemoteAccess = () => this.client.post<T.RemoteAccess>("/system/remote-access/check");

  // IP reputation from AbuseIPDB. `refresh` asks AbuseIPDB again instead of using the server's cached answer.
  ipIntelSettings = () => this.client.get<T.IpIntelSettings>("/ip-intel/settings");
  updateIpIntelSettings = (body: T.IpIntelSettingsUpdate) => this.client.put<T.IpIntelSettings>("/ip-intel/settings", body);
  ipReputation = (ip: string, refresh = false) => this.client.get<T.IpReputation>("/ip-intel/lookup", { query: { ip, refresh } });

  // Bots
  bots = () => this.client.get<T.Page<T.Bot>>("/bots");
  bot = (id: string) => this.client.get<T.Bot>(`/bots/${id}`);
  createBot = (body: { name: string; allowed_origins: string[]; config?: Partial<T.BotConfig> }) => this.client.post<T.Bot>("/bots", body);
  updateBot = (id: string, body: { name?: string; enabled?: boolean; allowed_origins?: string[]; config?: Partial<T.BotConfig> }) =>
    this.client.patch<T.Bot>(`/bots/${id}`, body);
  botEmbed = (id: string) => this.client.get<T.BotEmbed>(`/bots/${id}/embed`);
  botCache = (id: string) => this.client.get<T.BotCacheStats>(`/bots/${id}/cache`);
  clearBotCache = (id: string) => this.client.post<T.BotCacheStats>(`/bots/${id}/cache/clear`);
  uploadBotMedia = (id: string, kind: "logo" | "bubble_icon", file: File) => {
    const form = new FormData();
    form.set("kind", kind);
    form.set("file", file);
    return this.client.post<{ media_id: string; url: string }>(`/bots/${id}/media`, undefined, { form });
  };
  mediaUrl = (mediaId: string) => `${this.client.baseUrl}/media/${encodeURIComponent(mediaId)}`;

  // Knowledge
  sources = (botId: string, query: Query = {}) => this.client.get<T.Page<T.Source>>(`/bots/${botId}/sources`, { query });
  /** One request per file, in order: each request may carry up to 1 GB, so a
   *  batch of big files would not fit in one. Stops at the first refusal; files
   *  sent before it are already queued. */
  uploadFiles = async (botId: string, files: File[], onFile?: (index: number, file: File) => void) => {
    const items: T.Source[] = [];
    for (const [index, file] of files.entries()) {
      onFile?.(index, file);
      const form = new FormData();
      form.append("files", file);
      const sent = await this.client.post<{ items: T.Source[] }>(`/bots/${botId}/sources/files`, undefined, { form });
      items.push(...sent.items);
    }
    return { items };
  };
  addUrl = (botId: string, body: { url: string; crawl?: { max_depth: number; max_pages: number; use_sitemap: boolean; recrawl_every_hours: number | null } }) =>
    this.client.post<T.Source>(`/bots/${botId}/sources/urls`, body);
  reingest = (id: string) => this.client.post<T.Source>(`/sources/${id}/reingest`);
  deleteSource = (id: string) => this.client.delete<void>(`/sources/${id}`);
  chunks = (botId: string, query: Query) => this.client.get<T.Page<T.Chunk>>(`/bots/${botId}/chunks`, { query });
  images = (botId: string, query: Query) => this.client.get<T.Page<T.KImage>>(`/bots/${botId}/images`, { query });
  imageFileUrl = (imageId: string) => `${this.client.baseUrl}/images/${encodeURIComponent(imageId)}/file`;
  review = (botId: string, query: Query) => this.client.get<T.Page<T.ReviewItem>>(`/bots/${botId}/review`, { query });
  decide = (botId: string, items: { type: "chunk" | "image"; id: string }[], action: "approve" | "exclude") =>
    this.client.post<{ updated: number; missing: string[] }>(`/bots/${botId}/review/decisions`, { items, action });
  setItemState = (type: "chunk" | "image", id: string, state: T.ItemState) =>
    this.client.patch<T.Chunk | T.KImage>(`/${type}s/${id}`, { state });
  retrievalPreview = (botId: string, question: string, top_k?: number) =>
    this.client.post<T.RetrievalPreview>(`/bots/${botId}/retrieval-preview`, { question, top_k });

  // Requests
  requests = (query: Query) => this.client.get<T.Page<T.RequestRow>>("/requests", { query });
  request = (id: number) => this.client.get<T.RequestRow>(`/requests/${id}`);

  // Bans
  bans = (query: Query) => this.client.get<T.Page<T.Ban>>("/bans", { query });
  permanentReview = () => this.client.get<T.Page<T.Ban>>("/bans/permanent-review");
  createBan = (body: { network: string; reason: string; duration_hours: number | null; scope?: "install" | "bot"; bot_id?: string }) =>
    this.client.post<T.Ban>("/bans", body);
  /** Plain lift sends no body; `{ mistake: true }` also clears the score and keeps the ban out of escalation. */
  liftBan = (id: string, body?: T.LiftBan) => this.client.post<T.Ban>(`/bans/${id}/lift`, body);
  confirmPermanent = (id: string) => this.client.post<T.Ban>(`/bans/${id}/confirm-permanent`);
  dismissFlag = (id: string) => this.client.post<T.Ban>(`/bans/${id}/dismiss-flag`);
  score = (ipHash: string) => this.client.get<T.ScoreHistory>(`/scores/${encodeURIComponent(ipHash)}`);
  exemptions = () => this.client.get<T.Page<T.Exemption>>("/exemptions");
  addExemption = (network: string, note: string) => this.client.post<T.Exemption>("/exemptions", { network, note });
  deleteExemption = (id: string) => this.client.delete<void>(`/exemptions/${id}`);

  // Providers and prices
  providers = () => this.client.get<T.Page<T.Provider>>("/providers");
  createProvider = (body: { name: string; kind: T.ProviderKind; base_url?: string; credentials: Record<string, string>; enabled?: boolean }) =>
    this.client.post<T.Provider>("/providers", body);
  updateProvider = (id: string, body: { name?: string; base_url?: string | null; enabled?: boolean; credentials?: Record<string, string> }) =>
    this.client.patch<T.Provider>(`/providers/${id}`, body);
  deleteProvider = (id: string) => this.client.delete<void>(`/providers/${id}`);
  testProvider = (id: string) => this.client.post<{ ok: boolean; latency_ms: number; detail: string | null }>(`/providers/${id}/test`);
  prices = (query: Query = {}) => this.client.get<T.Page<T.Price>>("/prices", { query: { limit: 200, ...query } });
  savePrice = (body: Omit<T.Price, "id" | "source">) => this.client.put<T.Price>("/prices", body);
  deletePrice = (id: string) => this.client.delete<void>(`/prices/${id}`);
  importPrices = () => this.client.post<{ added: number; updated: number; kept_manual: number }>("/prices/import-defaults");
  revertPrice = (id: string) => this.client.post<T.Price>(`/prices/${id}/revert`);
  priceCatalog = () => this.client.get<T.PriceCatalog>("/prices/catalog");
  refreshPriceCatalog = () => this.client.post<T.PriceCatalog>("/prices/catalog/refresh");
  catalogModels = (query: Query = {}) => this.client.get<T.Page<T.CatalogModel>>("/prices/catalog/models", { query });
  modelsInUse = () => this.client.get<T.Page<T.ModelInUse>>("/prices/in-use");

  // Settings and admins
  settings = () => this.client.get<T.Settings>("/settings");
  updateSettings = (body: Partial<Pick<T.Settings, "gateway_policy" | "answer_mode" | "test_spend_cap_usd" | "defaults" | "auto_price_updates" | "require_totp">>) =>
    this.client.patch<T.Settings>("/settings", body);
  rotateKeys = () => this.client.post<{ rotated_at: string }>("/settings/signing-keys/rotate");
  admins = () => this.client.get<T.Page<T.Admin>>("/admins");
  createAdmin = (body: T.AdminCreate) => this.client.post<T.Admin>("/admins", body);
  updateAdmin = (id: string, body: T.AdminUpdate) => this.client.patch<T.Admin>(`/admins/${id}`, body);
  resetTotp = (id: string) => this.client.post<void>(`/admins/${id}/reset-totp`);
  deleteAdmin = (id: string) => this.client.delete<void>(`/admins/${id}`);

  // Overview and cost
  overview = (range: string, botId?: string) => this.client.get<T.Overview>("/overview", { query: { range, bot_id: botId } });
  actualSpend = (query: Query) => this.client.get<T.ActualSpend>("/cost/actual", { query });
  tokenAverages = (botId?: string) => this.client.get<{ stages: T.StageAverage[] }>("/cost/token-averages", { query: { bot_id: botId } });
  calculate = (body: T.CalculatorRequest) => this.client.post<T.CalculatorResponse>("/cost/calculator", body);

  // Playground
  run = (body: { bot_id: string; messages: T.Message[]; overrides?: T.Overrides }) => this.client.post<T.RunResult>("/playground/run", body);
  compare = (body: { bot_id: string; messages: T.Message[]; setups: T.CompareSetup[] }) =>
    this.client.post<{ results: T.CompareResult[] }>("/playground/compare", body);
  testSets = (botId: string) => this.client.get<T.Page<T.TestSet>>(`/bots/${botId}/test-sets`);
  createTestSet = (botId: string, name: string) => this.client.post<T.TestSet>(`/bots/${botId}/test-sets`, { name });
  renameTestSet = (id: string, name: string) => this.client.patch<T.TestSet>(`/test-sets/${id}`, { name });
  deleteTestSet = (id: string) => this.client.delete<void>(`/test-sets/${id}`);
  testCases = (setId: string) => this.client.get<T.Page<T.TestCase>>(`/test-sets/${setId}/cases`, { query: { limit: 200 } });
  createTestCase = (setId: string, body: T.TestCaseInput) => this.client.post<T.TestCase>(`/test-sets/${setId}/cases`, body);
  updateTestCase = (id: string, body: Partial<T.TestCaseInput>) => this.client.patch<T.TestCase>(`/test-cases/${id}`, body);
  deleteTestCase = (id: string) => this.client.delete<void>(`/test-cases/${id}`);
  startTestRun = (setId: string, overrides?: T.Overrides) => this.client.post<T.TestRun>(`/test-sets/${setId}/runs`, { overrides });
  testRuns = (query: Query) => this.client.get<T.Page<T.TestRun>>("/test-runs", { query });
  /** With `includeResults: false` the server sends only the run row (cheap; for polling). */
  testRun = (id: string, includeResults = true) =>
    this.client.get<T.TestRunDetail>(`/test-runs/${id}`, { query: { include_results: includeResults } });
  cancelTestRun = (id: string) => this.client.post<T.TestRun>(`/test-runs/${id}/cancel`);
}
