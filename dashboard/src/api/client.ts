/** Error raised for any non-2xx answer or network failure. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(status: number, code: string, requestId: string | null) {
    super(code);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

export interface RequestOptions {
  query?: Record<string, string | number | boolean | null | undefined>;
  body?: unknown;
  form?: FormData;
  /** Do not treat a 401 as "session expired" (used by the login call). */
  skipAuthRedirect?: boolean;
  signal?: AbortSignal;
}

export interface ApiClientOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  onUnauthorized?: () => void;
  /** Reads the CSRF cookie when no token was set explicitly. */
  cookieSource?: () => string;
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);
const CSRF_HEADER = "X-CSRF-Token";
const CSRF_COOKIE = "csrf_token";

/**
 * Small typed fetch wrapper for the admin API. It sends the session cookie,
 * adds the CSRF header on unsafe methods, turns the error envelope into an
 * ApiError and reports expired sessions.
 */
export class ApiClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;
  private readonly onUnauthorized: () => void;
  private readonly cookieSource: () => string;
  private csrfToken: string | null = null;

  constructor(options: ApiClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? "/api").replace(/\/+$/, "");
    this.fetchImpl = options.fetchImpl ?? ((...args) => fetch(...args));
    this.onUnauthorized = options.onUnauthorized ?? (() => undefined);
    this.cookieSource = options.cookieSource ?? (() => (typeof document === "undefined" ? "" : document.cookie));
  }

  setCsrfToken(token: string | null): void {
    this.csrfToken = token;
  }

  get<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return this.request<T>("GET", path, options);
  }

  post<T>(path: string, body?: unknown, options: RequestOptions = {}): Promise<T> {
    return this.request<T>("POST", path, { ...options, body });
  }

  put<T>(path: string, body?: unknown, options: RequestOptions = {}): Promise<T> {
    return this.request<T>("PUT", path, { ...options, body });
  }

  patch<T>(path: string, body?: unknown, options: RequestOptions = {}): Promise<T> {
    return this.request<T>("PATCH", path, { ...options, body });
  }

  delete<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return this.request<T>("DELETE", path, options);
  }

  async request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    let body: BodyInit | undefined;
    if (options.form) {
      body = options.form;
    } else if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(options.body);
    }
    if (!SAFE_METHODS.has(method.toUpperCase())) {
      const token = this.currentCsrfToken();
      if (token) headers[CSRF_HEADER] = token;
    }

    let response: Response;
    try {
      response = await this.fetchImpl(this.buildUrl(path, options.query), {
        method,
        headers,
        body,
        credentials: "same-origin",
        signal: options.signal,
      });
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
      throw new ApiError(0, "network_error", null);
    }

    if (response.status === 401 && !options.skipAuthRedirect) {
      this.csrfToken = null;
      this.onUnauthorized();
    }
    if (!response.ok) throw await this.toError(response);
    if (response.status === 204) return undefined as T;
    const text = await response.text();
    if (!text) return undefined as T;
    try {
      return JSON.parse(text) as T;
    } catch {
      throw new ApiError(response.status, "invalid_response", response.headers.get("X-Request-ID"));
    }
  }

  private currentCsrfToken(): string | null {
    if (this.csrfToken) return this.csrfToken;
    const match = this.cookieSource()
      .split(";")
      .map((part) => part.trim())
      .find((part) => part.startsWith(`${CSRF_COOKIE}=`));
    return match ? decodeURIComponent(match.slice(CSRF_COOKIE.length + 1)) : null;
  }

  private buildUrl(path: string, query?: RequestOptions["query"]): string {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(query ?? {})) {
      if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
    }
    const qs = params.toString();
    return `${this.baseUrl}${path.startsWith("/") ? path : `/${path}`}${qs ? `?${qs}` : ""}`;
  }

  private async toError(response: Response): Promise<ApiError> {
    let code = `http_${response.status}`;
    let requestId = response.headers.get("X-Request-ID");
    try {
      const data: unknown = await response.json();
      if (data && typeof data === "object") {
        const envelope = data as Record<string, unknown>;
        if (typeof envelope.error === "string") code = envelope.error;
        if (typeof envelope.request_id === "string") requestId = envelope.request_id;
      }
    } catch {
      // Not JSON (for example a proxy error page): keep the generic code.
    }
    return new ApiError(response.status, code, requestId);
  }
}
