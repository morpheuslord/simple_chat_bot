const SCRIPT_URL = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";

interface TurnstileOptions {
  sitekey: string;
  action: string;
  cData: string;
  theme: "auto";
  retry: "auto";
  "retry-interval": number;
  "refresh-expired": "auto";
  "refresh-timeout": "auto";
  callback: (token: string) => void;
  "error-callback": (errorCode?: string) => boolean;
  "expired-callback": () => void;
  "timeout-callback": () => void;
}

interface TurnstileApi {
  render(container: HTMLElement, options: TurnstileOptions): string;
  remove(widgetId: string): void;
}

// Turnstile retries and refreshes on its own; these bound how long we wait.
const RETRY_INTERVAL_MS = 8000;
// Shorter than the server's 120 s challenge life, so a stuck check fails first.
const DEADLINE_MS = 100_000;
const MAX_ERRORS = 3;
// Documented config errors that cannot succeed on retry: invalid or unknown
// sitekey, domain not allowed, sitekey disabled or in the wrong region, and a
// wrong visitor clock.
const FATAL_ERRORS = new Set(["110100", "110110", "110200", "200100", "400020", "400021", "400070"]);

// Why the human check could not give a token. "unavailable": the Turnstile
// script never loaded (blocked or offline). "failed": the check itself failed
// or ran out of time.
export type TurnstileFailure = "unavailable" | "failed";

// The only error solve() rejects with, so callers can tell a failed human
// check apart from anything else that went wrong.
export class TurnstileError extends Error {
  constructor(public readonly reason: TurnstileFailure) {
    super(reason === "unavailable" ? "turnstile unavailable" : "turnstile failed");
    this.name = "TurnstileError";
  }
}

declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

// Loads Turnstile only when needed and runs one challenge at a time.
export class TurnstileGate {
  private loading: Promise<TurnstileApi> | null = null;

  constructor(
    private readonly siteKey: string,
    private readonly doc: Document = document,
    private readonly scriptUrl: string = SCRIPT_URL,
    private readonly deadlineMs: number = DEADLINE_MS,
  ) {}

  private load(): Promise<TurnstileApi> {
    const win = this.doc.defaultView;
    if (win?.turnstile) return Promise.resolve(win.turnstile);
    if (this.loading) return this.loading;
    this.loading = new Promise<TurnstileApi>((resolve, reject) => {
      const script = this.doc.createElement("script");
      script.src = this.scriptUrl;
      script.async = true;
      script.defer = true;
      script.onload = () => {
        const api = this.doc.defaultView?.turnstile;
        if (api) resolve(api);
        else this.fail(reject);
      };
      script.onerror = () => this.fail(reject);
      this.doc.head.appendChild(script);
    });
    return this.loading;
  }

  private fail(reject: (e: Error) => void): void {
    this.loading = null;
    reject(new TurnstileError("unavailable"));
  }

  // Resolves with a token bound to this nonce. Rejects on a fatal error, after
  // repeated errors, or when the deadline runs out. Expiry and interactive
  // timeouts are left to Turnstile's own refresh.
  async solve(container: HTMLElement, nonce: string): Promise<string> {
    const api = await this.load();
    return new Promise<string>((resolve, reject) => {
      let id: string | null = null;
      let done = false;
      let errors = 0;
      const remove = (): void => {
        if (id === null) return;
        try {
          api.remove(id);
        } catch {
          // widget already gone
        }
      };
      const finish = (action: () => void): void => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        remove();
        action();
      };
      const fail = (): void => finish(() => reject(new TurnstileError("failed")));
      const timer = setTimeout(fail, this.deadlineMs);
      try {
        id = api.render(container, {
          sitekey: this.siteKey,
          action: "chat",
          cData: nonce,
          theme: "auto",
          retry: "auto",
          "retry-interval": RETRY_INTERVAL_MS,
          "refresh-expired": "auto",
          "refresh-timeout": "auto",
          callback: (token) => finish(() => resolve(token)),
          "error-callback": (code) => {
            errors += 1;
            if (errors >= MAX_ERRORS || (code !== undefined && FATAL_ERRORS.has(code))) fail();
            return true;
          },
          "expired-callback": () => undefined,
          "timeout-callback": () => undefined,
        });
        // A callback that fired during render could not remove the widget yet.
        if (done) remove();
      } catch {
        fail();
      }
    });
  }
}
