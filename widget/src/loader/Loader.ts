// Host-page loader. Creates the chat iframe and resizes it on request.
// It holds no secrets and makes no network calls of its own.
import type { FrameLayout } from "../widget/types";

const BOT_ID_PATTERN = /^[A-Za-z0-9_-]{1,64}$/;
const NARROW_VIEWPORT = 520;
const FRAME_ID = "scb-chat-frame";
// The frame until the widget says otherwise: a 56px launcher 24px from the
// corner, and a 380 by 588 panel above it, each with 12px of shadow room.
const DEFAULT_LAYOUT: FrameLayout = {
  side: "right",
  margin_x: 12,
  margin_y: 12,
  closed_width: 80,
  closed_height: 80,
  open_width: 404,
  open_height: 680,
};
// What a layout from the widget may ask for, whatever it sends.
const MAX_MARGIN = 64;
const MIN_SIZE = 40;
const MAX_SIZE = 1200;

type FrameState = "closed" | "open";

export interface LoaderOptions {
  botId: string;
  chatOrigin: string;
  // Set by data-position on the script tag; null follows the bot's own look.
  position: "left" | "right" | null;
}

export class Loader {
  private frame: HTMLIFrameElement | null = null;
  private state: FrameState = "closed";
  private requestedHeight: number | null = null;
  private layout: FrameLayout = DEFAULT_LAYOUT;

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
    const attr = script.getAttribute("data-position");
    const position = attr === "left" || attr === "right" ? attr : null;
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
      case "scb:layout": {
        const layout = Loader.readLayout(data);
        if (!layout) return;
        this.layout = layout;
        break;
      }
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

  // Accepts a layout only when every field is usable, and keeps each number
  // inside sane bounds so the frame can never cover the whole host page.
  private static readLayout(data: object): FrameLayout | null {
    const d = data as Partial<Record<keyof FrameLayout, unknown>>;
    if (d.side !== "left" && d.side !== "right") return null;
    const fields = ["margin_x", "margin_y", "closed_width", "closed_height", "open_width", "open_height"] as const;
    const values: number[] = [];
    for (const field of fields) {
      const value = d[field];
      if (typeof value !== "number" || !Number.isFinite(value)) return null;
      const [low, high] = field.startsWith("margin") ? [0, MAX_MARGIN] : [MIN_SIZE, MAX_SIZE];
      values.push(Math.round(Math.min(high, Math.max(low, value))));
    }
    const [margin_x = 0, margin_y = 0, closed_width = 0, closed_height = 0, open_width = 0, open_height = 0] = values;
    return { side: d.side, margin_x, margin_y, closed_width, closed_height, open_width, open_height };
  }

  // Every property is set !important: an inline !important beats the host
  // page's own rules, even its !important ones (a common
  // "iframe { height: auto !important }" would otherwise squash the chat).
  // Display and visibility are left alone, so a site can still hide the chat
  // on some pages with its own CSS.
  private readonly applySize = (): void => {
    if (!this.frame) return;
    const vw = this.win.innerWidth;
    const vh = this.win.innerHeight;
    const layout = this.layout;
    const side = this.options.position ?? layout.side;
    const props: Record<string, string> = {
      position: "fixed",
      margin: "0",
      padding: "0",
      border: "0",
      "z-index": "2147483647",
      "color-scheme": "normal",
      background: "transparent",
      "min-width": "0",
      "min-height": "0",
      "max-width": "100vw",
      "max-height": "100vh",
    };
    if (this.state === "open" && vw <= NARROW_VIEWPORT) {
      Object.assign(props, { inset: "0", width: "100%", height: "100%" });
    } else {
      // Never wider or taller than the viewport minus the margins.
      const roomX = Math.max(0, vw - layout.margin_x * 2);
      const roomY = Math.max(0, vh - layout.margin_y * 2);
      props.bottom = `${layout.margin_y}px`;
      props[side] = `${layout.margin_x}px`;
      if (this.state === "open") {
        const wanted = this.requestedHeight ?? layout.open_height;
        props.width = `${Math.min(layout.open_width, roomX)}px`;
        props.height = `${Math.max(layout.closed_height, Math.min(wanted, layout.open_height, roomY))}px`;
      } else {
        props.width = `${Math.min(layout.closed_width, roomX)}px`;
        props.height = `${Math.min(layout.closed_height, roomY)}px`;
      }
    }
    const style = this.frame.style;
    style.cssText = "";
    for (const [name, value] of Object.entries(props)) style.setProperty(name, value, "important");
  };
}
