export interface FieldError {
  path: string;
  message: string;
}

/** What the person sees when the server sent no message of its own (a proxy page, no answer at all). */
function fallbackMessage(status: number, code: string): string {
  if (code === "offline") return "You are offline.";
  if (status === 0) return "Cannot reach the console's server.";
  if (status === 502 || status === 503 || status === 504) return "The server is not answering right now.";
  if (status >= 500) return "The server ran into a problem.";
  if (status === 401) return "Your session ended.";
  if (status === 403) return "This was refused.";
  if (status === 404) return "Not found.";
  if (status === 429) return "Too many requests. Wait a moment.";
  return code;
}

/** Error raised for any non-2xx answer or network failure. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly fields: FieldError[];
  readonly retryAfter: number | null;

  constructor(
    status: number,
    code: string,
    requestId: string | null,
    message?: string,
    fields: FieldError[] = [],
    retryAfter: number | null = null,
  ) {
    super(message || fallbackMessage(status, code));
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.fields = fields;
    this.retryAfter = retryAfter;
  }
}

export interface RequestOptions {
  query?: Record<string, string | number | boolean | null | undefined>;
  body?: unknown;
  form?: FormData;
  /** Do not treat a 401 as "session expired" (used by the login call and code checks). */
  skipAuthRedirect?: boolean;
  signal?: AbortSignal;
}

export interface ApiClientOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  onUnauthorized?: () => void;
  /** Called when the server says this account lacks access (403 forbidden), e.g. after a role change. */
  onForbidden?: (error: ApiError) => void;
  /** Reads the CSRF cookie when no token was set explicitly. */
  cookieSource?: () => string;
  /** Whether the browser thinks it is online; a failed call while offline says so instead of blaming the server. */
  onlineSource?: () => boolean;
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);
const CSRF_HEADER = "X-CSRF-Token";
const CSRF_COOKIES = ["__Host-scb_csrf", "scb_csrf"];

/**
 * Small typed fetch wrapper for the admin API. It sends the session cookie,
 * adds the CSRF header on unsafe methods, turns the error envelope into an
 * ApiError and reports expired sessions and missing access.
 */
export class ApiClient {
  readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;
  private readonly onUnauthorized: () => void;
  private readonly onForbidden: (error: ApiError) => void;
  private readonly cookieSource: () => string;
  private readonly onlineSource: () => boolean;
  private csrfToken: string | null = null;

  constructor(options: ApiClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? "/api/v1").replace(/\/+$/, "");
    this.fetchImpl = options.fetchImpl ?? ((...args) => fetch(...args));
    this.onUnauthorized = options.onUnauthorized ?? (() => undefined);
    this.onForbidden = options.onForbidden ?? (() => undefined);
    this.cookieSource = options.cookieSource ?? (() => (typeof document === "undefined" ? "" : document.cookie));
    this.onlineSource = options.onlineSource ?? (() => typeof navigator === "undefined" || navigator.onLine !== false);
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
      throw new ApiError(0, this.onlineSource() ? "network_error" : "offline", null);
    }

    if (response.status === 401 && !options.skipAuthRedirect) {
      this.csrfToken = null;
      this.onUnauthorized();
    }
    if (!response.ok) {
      const error = await this.toError(response);
      // A failed CSRF check is also a 403, but it says nothing about the account's access.
      if (error.status === 403 && error.code === "forbidden") this.onForbidden(error);
      throw error;
    }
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
    const parts = this.cookieSource()
      .split(";")
      .map((part) => part.trim());
    for (const name of CSRF_COOKIES) {
      const match = parts.find((part) => part.startsWith(`${name}=`));
      if (match) return decodeURIComponent(match.slice(name.length + 1));
    }
    return null;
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
    let message: string | undefined;
    let fields: FieldError[] = [];
    let requestId = response.headers.get("X-Request-ID");
    const retry = Number(response.headers.get("Retry-After"));
    try {
      const data: unknown = await response.json();
      if (data && typeof data === "object") {
        const envelope = data as Record<string, unknown>;
        if (typeof envelope.request_id === "string") requestId = envelope.request_id;
        const err = envelope.error;
        if (typeof err === "string") code = err;
        else if (err && typeof err === "object") {
          const detail = err as Record<string, unknown>;
          if (typeof detail.code === "string") code = detail.code;
          if (typeof detail.message === "string") message = detail.message;
          if (Array.isArray(detail.fields)) {
            fields = detail.fields.filter(
              (f): f is FieldError =>
                !!f && typeof f === "object" && typeof (f as FieldError).path === "string" && typeof (f as FieldError).message === "string",
            );
          }
        }
      }
    } catch {
      // Not JSON (for example a proxy error page): keep the generic code.
    }
    return new ApiError(response.status, code, requestId, message, fields, Number.isFinite(retry) && retry > 0 ? retry : null);
  }
}
