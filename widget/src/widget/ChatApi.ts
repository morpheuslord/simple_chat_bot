import {
  ApiError,
  type ChallengeResponse,
  type ChatResponse,
  type ErrorCode,
  type ReplyImage,
  type VerifyResponse,
} from "./types";

const ERROR_CODES: readonly ErrorCode[] = ["reverify", "slow_down", "blocked", "unavailable", "bad_request"];

// Talks to the public HTTP API. Always throws ApiError, never raw fetch errors.
export class ChatApi {
  constructor(
    private readonly baseUrl: string = "",
    private readonly fetchFn: typeof fetch = (...args) => fetch(...args),
    private readonly now: () => number = () => Date.now(),
  ) {}

  challenge(ticket: string): Promise<ChallengeResponse> {
    return this.post("/v1/session/challenge", { ticket }, {}, (d) => {
      const o = d as Partial<ChallengeResponse>;
      if (typeof o.challenge_id !== "string" || typeof o.nonce !== "string") return null;
      return { challenge_id: o.challenge_id, nonce: o.nonce, action: "chat" };
    });
  }

  verify(challengeId: string, turnstileToken: string): Promise<VerifyResponse> {
    return this.post(
      "/v1/session/verify",
      { challenge_id: challengeId, turnstile_token: turnstileToken },
      {},
      (d) => {
        const o = d as Partial<VerifyResponse>;
        if (typeof o.session_key !== "string" || !o.session_key) return null;
        return {
          session_key: o.session_key,
          expires_in: Number.isFinite(o.expires_in) ? Number(o.expires_in) : 0,
          messages_left: Number.isFinite(o.messages_left) ? Number(o.messages_left) : 0,
        };
      },
    );
  }

  chat(sessionKey: string, seq: number, message: string): Promise<ChatResponse> {
    return this.post(
      "/v1/chat",
      { message },
      { Authorization: `Bearer ${sessionKey}`, "X-Seq": String(seq) },
      (d) => {
        const o = d as Partial<ChatResponse>;
        if (typeof o.reply !== "string") return null;
        return {
          reply: o.reply,
          label: typeof o.label === "string" ? o.label : "answered",
          images: ChatApi.cleanImages(o.images),
          messages_left: Number.isFinite(o.messages_left) ? Number(o.messages_left) : 0,
          notice: o.notice === "warning" ? "warning" : null,
        };
      },
    );
  }

  private static cleanImages(value: unknown): ReplyImage[] {
    if (!Array.isArray(value)) return [];
    const out: ReplyImage[] = [];
    for (const item of value) {
      if (typeof item !== "object" || item === null) continue;
      const { url, caption } = item as { url?: unknown; caption?: unknown };
      if (typeof url !== "string") continue;
      out.push({ url, caption: typeof caption === "string" ? caption : null });
    }
    return out;
  }

  private async post<T>(
    path: string,
    body: unknown,
    headers: Record<string, string>,
    parse: (data: unknown) => T | null,
  ): Promise<T> {
    let response: Response;
    try {
      response = await this.fetchFn(this.baseUrl + path, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...headers },
        body: JSON.stringify(body),
        credentials: "omit",
        cache: "no-store",
      });
    } catch {
      throw new ApiError("unavailable", 0);
    }
    let data: unknown;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) throw this.toError(response, data);
    if (typeof data !== "object" || data === null) throw new ApiError("unavailable", response.status);
    const parsed = parse(data);
    if (parsed === null) throw new ApiError("unavailable", response.status);
    return parsed;
  }

  // Retry-After is either whole seconds or an HTTP date; anything else is ignored.
  private retryAfter(value: string | null): number | null {
    const raw = value?.trim() ?? "";
    if (raw === "") return null;
    if (/^\d+$/.test(raw)) {
      const seconds = Number.parseInt(raw, 10);
      return Number.isSafeInteger(seconds) ? seconds : null;
    }
    // Only the IMF-fixdate form, e.g. "Wed, 21 Oct 2026 07:28:00 GMT".
    if (!/^[A-Za-z]{3}, \d{2} [A-Za-z]{3} \d{4} \d{2}:\d{2}:\d{2} GMT$/.test(raw)) return null;
    const at = Date.parse(raw);
    if (!Number.isFinite(at)) return null;
    return Math.max(0, Math.ceil((at - this.now()) / 1000));
  }

  private toError(response: Response, data: unknown): ApiError {
    const raw = (data as { error?: unknown } | null)?.error;
    let code: ErrorCode = ERROR_CODES.find((c) => c === raw) ?? "unavailable";
    if (typeof raw !== "string" || !ERROR_CODES.includes(raw as ErrorCode)) {
      if (response.status === 401) code = "reverify";
      else if (response.status === 429) code = "slow_down";
      else if (response.status === 403) code = "blocked";
      else if (response.status === 400) code = "bad_request";
    }
    return new ApiError(code, response.status, this.retryAfter(response.headers.get("Retry-After")));
  }
}
