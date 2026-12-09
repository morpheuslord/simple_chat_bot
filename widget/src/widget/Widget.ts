import { ChatApi } from "./ChatApi";
import { ChatController } from "./ChatController";
import { ChatPanel, type PanelMode } from "./ChatPanel";
import { HostBridge } from "./HostBridge";
import { OriginGuard } from "./OriginGuard";
import { SessionManager } from "./SessionManager";
import { TurnstileGate } from "./TurnstileGate";
import type { ScbConfig } from "./types";

const DEFAULT_MAX_CHARS = 500;
const HARD_MAX_CHARS = 2000;

// Wires everything together inside the iframe page.
export class Widget {
  constructor(
    private readonly win: Window = window,
    private readonly fetchFn: typeof fetch = (...args) => fetch(...args),
  ) {}

  static readConfig(doc: Document): ScbConfig | null {
    const node = doc.getElementById("scb-config");
    if (!node?.textContent) return null;
    let data: unknown;
    try {
      data = JSON.parse(node.textContent);
    } catch {
      return null;
    }
    if (typeof data !== "object" || data === null) return null;
    const c = data as Partial<ScbConfig>;
    if (typeof c.bot_id !== "string" || typeof c.ticket !== "string") return null;
    if (!Array.isArray(c.allowed_origins)) return null;
    const max = Number.isInteger(c.max_message_chars) ? Number(c.max_message_chars) : DEFAULT_MAX_CHARS;
    const messages = (typeof c.messages === "object" && c.messages !== null ? c.messages : {}) as Partial<
      ScbConfig["messages"]
    >;
    return {
      bot_id: c.bot_id,
      ticket: c.ticket,
      allowed_origins: c.allowed_origins.filter((o): o is string => typeof o === "string"),
      turnstile_site_key: typeof c.turnstile_site_key === "string" ? c.turnstile_site_key : "",
      look: typeof c.look === "object" && c.look !== null ? c.look : {},
      messages: {
        greeting: typeof messages.greeting === "string" ? messages.greeting : "",
        privacy_notice: typeof messages.privacy_notice === "string" ? messages.privacy_notice : "",
      },
      max_message_chars: Math.min(Math.max(max, 1), HARD_MAX_CHARS),
    };
  }

  // Returns the controller, or null when the page must stay inert.
  mount(): ChatController | null {
    const doc = this.win.document;
    const config = Widget.readConfig(doc);
    if (!config) return null;

    const ancestors = this.ancestorOrigins();
    const referrer = doc.referrer;
    const guard = new OriginGuard(config.allowed_origins);
    if (!guard.checkContext(ancestors, referrer)) return null;

    const mode: PanelMode = new URLSearchParams(this.win.location.search).get("mode") === "bubble" ? "bubble" : "panel";
    const bridge = new HostBridge(OriginGuard.parentOrigin(ancestors, referrer), this.win);
    const controller = new ChatController(
      config,
      new ChatApi("", this.fetchFn),
      new SessionManager(config.bot_id),
      new TurnstileGate(config.turnstile_site_key, doc),
      bridge,
    );
    const host = doc.getElementById("scb-root") ?? doc.body.appendChild(doc.createElement("div"));
    const panel = new ChatPanel(host, config, mode, {
      onSend: (text) => void controller.handleSend(text),
      onOpen: () => controller.handleOpen(),
      onClose: () => controller.handleClose(),
    });
    controller.bind(panel);
    bridge.listen(() => controller.toggle());
    controller.start();
    return controller;
  }

  private ancestorOrigins(): string[] | null {
    const list = this.win.location.ancestorOrigins;
    return list ? Array.from(list) : null;
  }
}
