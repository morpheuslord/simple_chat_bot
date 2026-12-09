// Host-page loader. Creates the chat iframe and resizes it on request.
// It holds no secrets and makes no network calls of its own.

const BOT_ID_PATTERN = /^[A-Za-z0-9_-]{1,64}$/;
const BUBBLE_SIZE = 80;
// The open panel floats 12px inside the frame so its shadow has room.
const PANEL_WIDTH = 404;
const PANEL_MAX_HEIGHT = 680;
const MARGIN = 12;
const NARROW_VIEWPORT = 520;
const FRAME_ID = "scb-chat-frame";

type FrameState = "closed" | "open";

export interface LoaderOptions {
  botId: string;
  chatOrigin: string;
  position: "left" | "right";
}

export class Loader {
  private frame: HTMLIFrameElement | null = null;
  private state: FrameState = "closed";
  private requestedHeight: number | null = null;

  constructor(
    private readonly options: LoaderOptions,
    private readonly win: Window = window,
  ) {}

  // Builds the options from the script tag; returns null if it is unusable.
  static fromScript(script: HTMLScriptElement | null, win: Window = window): Loader | null {
    if (!script) return null;
    const botId = script.getAttribute("data-bot") ?? "";
    if (!BOT_ID_PATTERN.test(botId)) return null;
    let origin: string;
    try {
      const url = new URL(script.src);
      if (url.protocol !== "https:" && !Loader.isLocalHttp(url)) return null;
      origin = url.origin;
    } catch {
      return null;
    }
    const position = script.getAttribute("data-position") === "left" ? "left" : "right";
    return new Loader({ botId, chatOrigin: origin, position }, win);
  }

  private static isLocalHttp(url: URL): boolean {
    return url.protocol === "http:" && (url.hostname === "localhost" || url.hostname === "127.0.0.1");
  }

  start(): HTMLIFrameElement | null {
    const doc = this.win.document;
    if (this.frame || doc.getElementById(FRAME_ID)) return this.frame;
    const frame = doc.createElement("iframe");
    frame.id = FRAME_ID;
    frame.title = "Chat assistant";
    frame.setAttribute("allow", "");
    frame.setAttribute("referrerpolicy", "strict-origin-when-cross-origin");
    frame.setAttribute("loading", "lazy");
    frame.src = `${this.options.chatOrigin}/embed/${encodeURIComponent(this.options.botId)}?mode=bubble`;
    this.frame = frame;
    this.applySize();
    doc.body.appendChild(frame);
    this.win.addEventListener("message", this.onMessage);
    this.win.addEventListener("resize", this.applySize);
    return frame;
  }

  stop(): void {
    this.win.removeEventListener("message", this.onMessage);
    this.win.removeEventListener("resize", this.applySize);
    this.frame?.remove();
    this.frame = null;
  }

  // Only the exact chat origin, coming from our own iframe, is trusted.
  private readonly onMessage = (event: MessageEvent): void => {
    if (!this.frame || event.origin !== this.options.chatOrigin) return;
    if (event.source !== this.frame.contentWindow) return;
    const data: unknown = event.data;
    if (typeof data !== "object" || data === null) return;
    const message = data as { type?: unknown; height?: unknown };
    switch (message.type) {
      case "scb:open":
        this.state = "open";
        break;
      case "scb:close":
        this.state = "closed";
        this.requestedHeight = null;
        break;
      case "scb:resize":
        if (typeof message.height === "number" && Number.isFinite(message.height)) {
          this.requestedHeight = message.height;
        }
        break;
      default:
        return;
    }
    this.applySize();
  };

  private readonly applySize = (): void => {
    if (!this.frame) return;
    const style = this.frame.style;
    const vw = this.win.innerWidth;
    const vh = this.win.innerHeight;
    const side = this.options.position;
    style.cssText = "";
    style.position = "fixed";
    style.border = "0";
    style.zIndex = "2147483647";
    style.colorScheme = "normal";
    style.background = "transparent";
    style.maxWidth = "100vw";
    style.maxHeight = "100vh";

    if (this.state === "open" && vw <= NARROW_VIEWPORT) {
      style.inset = "0";
      style.width = "100%";
      style.height = "100%";
      return;
    }
    style.bottom = `${MARGIN}px`;
    style[side] = `${MARGIN}px`;
    if (this.state === "open") {
      const wanted = this.requestedHeight ?? PANEL_MAX_HEIGHT;
      style.width = `${Math.min(PANEL_WIDTH, vw - MARGIN * 2)}px`;
      style.height = `${Math.max(BUBBLE_SIZE, Math.min(wanted, PANEL_MAX_HEIGHT, vh - MARGIN * 2))}px`;
    } else {
      style.width = `${BUBBLE_SIZE}px`;
      style.height = `${BUBBLE_SIZE}px`;
    }
  };
}
