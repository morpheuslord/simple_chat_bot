const SCRIPT_URL = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";

interface TurnstileOptions {
  sitekey: string;
  action: string;
  cData: string;
  theme: "auto";
  callback: (token: string) => void;
  "error-callback": () => void;
  "expired-callback": () => void;
  "timeout-callback": () => void;
}

interface TurnstileApi {
  render(container: HTMLElement, options: TurnstileOptions): string;
  remove(widgetId: string): void;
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
    reject(new Error("turnstile unavailable"));
  }

  // Resolves with a token bound to this nonce. Rejects on any failure.
  async solve(container: HTMLElement, nonce: string): Promise<string> {
    const api = await this.load();
    return new Promise<string>((resolve, reject) => {
      let id: string | null = null;
      const finish = (action: () => void): void => {
        if (id !== null) {
          try {
            api.remove(id);
          } catch {
            // widget already gone
          }
        }
        action();
      };
      const fail = (): void => finish(() => reject(new Error("turnstile failed")));
      try {
        id = api.render(container, {
          sitekey: this.siteKey,
          action: "chat",
          cData: nonce,
          theme: "auto",
          callback: (token) => finish(() => resolve(token)),
          "error-callback": fail,
          "expired-callback": fail,
          "timeout-callback": fail,
        });
      } catch {
        reject(new Error("turnstile failed"));
      }
    });
  }
}
