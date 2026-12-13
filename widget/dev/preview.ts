// Design preview for the chat widget. It mounts the real widget code and the
// real loader inside a mock company page, with a scripted stand-in for the
// API and Turnstile, so the look can be checked without a server.
//
// The chat runs in a srcdoc iframe, like the production iframe, so the
// loader's sizing and the transparent bubble frame are exercised for real.
//
// It opens on the default look: Margin, what a bot gets before its owner
// changes anything (no colours or shape options are sent). Touching any of
// the look toggles switches to "custom" and sends them. "Phone" shows the chat
// in a 320px-wide frame, the narrowest phone the widget supports.
//
// The "State" toggle makes the stand-in API misbehave on the next message,
// to show each graceful state: a slow answer, a provider failure, no
// connection, a failed human check, an expired session, a rate limit and a
// paused (banned) chat.
import widgetCss from "../src/widget/widget.css?inline";
import { Loader } from "../src/loader/Loader";
import { ChatApi } from "../src/widget/ChatApi";
import { ChatController, type Connectivity } from "../src/widget/ChatController";
import { ChatPanel, type PanelMode } from "../src/widget/ChatPanel";
import { HostBridge } from "../src/widget/HostBridge";
import { SessionManager } from "../src/widget/SessionManager";
import { TurnstileGate } from "../src/widget/TurnstileGate";
import type { BotLook, FontPreset, LauncherIcon, ReplyImage, ScbConfig, Theme } from "../src/widget/types";

// The loader only trusts messages from this origin; the preview fakes them.
const CHAT_ORIGIN = "https://chat.preview.invalid";
// Margin ultramarine first; the rest show that any brand colour stays readable.
const ACCENTS = ["#3341d6", "#0f766e", "#7c3aed", "#e11d48", "#f59e0b", "#1c2030"];

type Shape = NonNullable<BotLook["shape"]>;
type LauncherShape = NonNullable<NonNullable<BotLook["launcher"]>["shape"]>;
type HeaderStyle = NonNullable<NonNullable<BotLook["header"]>["style"]>;

interface Settings {
  // "default" sends no look options, so the widget shows Margin as is.
  look: "default" | "custom";
  viewport: "desktop" | "phone";
  theme: Theme;
  mode: PanelMode;
  accent: string;
  host: "light" | "dark";
  side: "left" | "right";
  font: FontPreset;
  launcher: LauncherShape;
  icon: LauncherIcon;
  header: HeaderStyle;
  messages: NonNullable<Shape["message_style"]>;
  density: NonNullable<Shape["density"]>;
  shadow: NonNullable<Shape["shadow"]>;
  // "empty" starts closed with no history, to show the teaser and starter questions.
  chat: "sample" | "empty";
  state: Scenario;
}

// What the stand-in API does with the next message.
type Scenario = "normal" | "slow" | "provider" | "offline" | "turnstile" | "expired" | "limited" | "banned";

const CHOICES = {
  look: ["default", "custom"],
  viewport: ["desktop", "phone"],
  theme: ["light", "dark", "auto"],
  mode: ["bubble", "panel"],
  side: ["right", "left"],
  host: ["light", "dark"],
  font: ["system", "humanist", "geometric", "serif", "mono", "rounded"],
  launcher: ["circle", "rounded-square", "pill"],
  icon: ["chat", "sparkle", "help", "headset"],
  header: ["minimal", "solid", "gradient"],
  messages: ["bubbles", "flat"],
  density: ["comfortable", "compact"],
  shadow: ["soft", "none", "strong"],
  chat: ["sample", "empty"],
  state: ["normal", "slow", "provider", "offline", "turnstile", "expired", "limited", "banned"],
} as const satisfies Record<Exclude<keyof Settings, "accent">, readonly string[]>;

// The toggles that are part of a bot's look; changing one leaves the default.
const LOOK_KEYS: readonly (keyof Settings)[] = ["accent", "font", "launcher", "icon", "header", "messages", "density", "shadow"];

const PORT_DIAGRAM = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">
<rect width="400" height="300" fill="#eef2f7"/>
<rect x="40" y="70" width="320" height="160" rx="14" fill="#1f2937"/>
<g fill="#9ca3af">${[0, 1, 2, 3].map((i) => `<rect x="${70 + i * 52}" y="110" width="38" height="30" rx="4"/>`).join("")}</g>
<g fill="#38bdf8">${[0, 1].map((i) => `<rect x="290" y="${105 + i * 45}" width="40" height="22" rx="4"/>`).join("")}</g>
<circle cx="80" cy="190" r="7" fill="#4ade80"/><circle cx="104" cy="190" r="7" fill="#fbbf24"/>
<text x="200" y="265" font-family="sans-serif" font-size="16" fill="#334155" text-anchor="middle">FL-400 front panel</text>
</svg>`;

// Scripted answers for the stand-in API, with a typing delay. The chosen
// scenario applies to the first message only, so a retry then succeeds.
class MockBackend implements Connectivity {
  private turn = 0;
  private armed: boolean;
  private up = true;
  private readonly listeners: (() => void)[] = [];

  constructor(
    private readonly image: ReplyImage,
    private readonly scenario: Scenario,
  ) {
    this.armed = scenario !== "normal";
  }

  readonly fetch: typeof fetch = async (input, init) => {
    const path = String(input);
    const body = JSON.parse(String(init?.body ?? "{}")) as { message?: string };
    const misbehave = path === "/v1/chat" && this.armed;
    if (misbehave) this.armed = false;
    await MockBackend.wait(path === "/v1/chat" ? (misbehave && this.scenario === "slow" ? 11_000 : 1400) : 250);
    if (path === "/v1/session/challenge") return MockBackend.json({ challenge_id: "c1", nonce: "n1", action: "chat" });
    if (path === "/v1/session/verify") return MockBackend.json({ session_key: "preview", expires_in: 3600, messages_left: 50 });
    if (misbehave) {
      const failure = this.failure();
      if (failure) return failure;
    }
    return MockBackend.json(this.reply(body.message ?? ""));
  };

  // The response for this scenario, or null to answer normally after all.
  private failure(): Response | null {
    switch (this.scenario) {
      case "provider":
        return MockBackend.json({ error: "unavailable", request_id: "preview" }, 503);
      case "expired":
        // The widget renews its session quietly and sends again.
        return MockBackend.json({ error: "reverify", request_id: "preview" }, 401);
      case "limited":
        return MockBackend.json({ error: "slow_down", request_id: "preview" }, 429, { "Retry-After": "45" });
      case "banned":
        // A graded ban: the notice says when to come back and quotes the reference.
        return MockBackend.json(
          { error: "blocked", request_id: "preview", retry_after_s: 1200, reference: "B-1A2B3C4D" },
          403,
          { "Retry-After": "1200" },
        );
      case "offline":
        // The connection drops; it comes back by itself after 6 seconds.
        this.up = false;
        setTimeout(() => {
          this.up = true;
          for (const fn of this.listeners) fn();
        }, 6000);
        throw new TypeError("Failed to fetch");
      default:
        return null;
    }
  }

  online(): boolean {
    return this.up;
  }

  onOnline(fn: () => void): void {
    this.listeners.push(fn);
  }

  private reply(message: string): Record<string, unknown> {
    const base = { label: "answered", images: [] as ReplyImage[], messages_left: 40, notice: null };
    if (/password|secret|admin|vulnerab|exploit/i.test(message)) {
      return { ...base, label: "refused", reply: "That's not something I can go into here. Our team at sales@fieldline.example can help with that." };
    }
    if (/port|panel|diagram|layout|picture|image/i.test(message)) {
      return { ...base, reply: "Here is the FL-400 front panel. The two blue ports on the right are the isolated RS-485 lines.", images: [this.image] };
    }
    const answers = [
      "Yes. Every FL-series gateway buffers up to 72 hours of readings locally and back-fills them once the uplink returns.",
      "Most teams start with the FL-200 for a single line and move to the FL-400 when they need more than eight PLCs. You can book a sizing call at https://fieldline.example/demo.",
    ];
    this.turn += 1;
    return { ...base, reply: answers[this.turn % answers.length] };
  }

  // In the "turnstile" scenario the first check fails, the next one passes.
  installTurnstile(win: Window): void {
    let failNext = this.scenario === "turnstile";
    (win as Window & { turnstile?: unknown }).turnstile = {
      render: (_el: HTMLElement, opts: { callback: (t: string) => void; "error-callback": (code?: string) => boolean }) => {
        const fail = failNext;
        failNext = false;
        setTimeout(() => (fail ? opts["error-callback"]("110100") : opts.callback("preview-token")), 500);
        return "preview-widget";
      },
      remove: () => undefined,
    };
  }

  private static wait(ms: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  private static json(data: unknown, status = 200, headers: Record<string, string> = {}): Response {
    return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json", ...headers } });
  }
}

// The mock company page, its toggles, and the mounted widget.
class PreviewStage {
  private settings: Settings;
  private loader: Loader | null = null;
  private panel: ChatPanel | null = null;
  private readonly slot: HTMLElement;
  private readonly controls: HTMLElement;
  private readonly image: ReplyImage;

  constructor(private readonly doc: Document) {
    const params = new URLSearchParams(doc.location.search);
    const pick = <T extends string>(key: string, allowed: readonly T[], fallback: T): T =>
      allowed.find((v) => v === params.get(key)) ?? fallback;
    this.settings = {
      look: pick("look", CHOICES.look, "default"),
      viewport: pick("viewport", CHOICES.viewport, "desktop"),
      theme: pick("theme", CHOICES.theme, "light"),
      mode: pick("mode", CHOICES.mode, "bubble"),
      accent: pick("accent", ACCENTS, ACCENTS[0] ?? "#3341d6"),
      host: pick("host", CHOICES.host, "light"),
      side: pick("side", CHOICES.side, "right"),
      font: pick("font", CHOICES.font, "system"),
      launcher: pick("launcher", CHOICES.launcher, "circle"),
      icon: pick("icon", CHOICES.icon, "chat"),
      header: pick("header", CHOICES.header, "minimal"),
      messages: pick("messages", CHOICES.messages, "bubbles"),
      density: pick("density", CHOICES.density, "comfortable"),
      shadow: pick("shadow", CHOICES.shadow, "soft"),
      chat: pick("chat", CHOICES.chat, "sample"),
      state: pick("state", CHOICES.state, "normal"),
    };
    const blob = new Blob([PORT_DIAGRAM], { type: "image/svg+xml" });
    this.image = { url: URL.createObjectURL(blob), caption: "FL-400 front panel and port layout" };
    this.controls = this.el("div", "pv-controls");
    this.slot = this.el("div", "pv-slot");
    this.buildPage();
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K, className = "", text?: string): HTMLElementTagNameMap[K] {
    const node = this.doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  private buildPage(): void {
    const style = this.el("style");
    style.textContent = PAGE_CSS;
    this.doc.head.appendChild(style);
    const main = this.el("main", "pv-main");
    const hero = this.el("section", "pv-hero");
    hero.append(
      this.el("p", "pv-kicker", "Fieldline"),
      this.el("h1", "", "Edge gateways for plants that never stop"),
      this.el("p", "pv-lede", "Collect PLC data over Modbus, OPC UA and MQTT, buffer it through outages, and ship it to your historian."),
    );
    main.append(this.controls, hero, this.slot);
    this.doc.body.appendChild(main);
    this.render();
  }

  private renderControls(): void {
    const group = (label: string, key: keyof Settings, values: readonly string[], swatch = false): HTMLElement => {
      const box = this.el("div", "pv-group");
      box.appendChild(this.el("span", "pv-label", label));
      for (const value of values) {
        const button = this.el("button", swatch ? "pv-swatch" : "pv-chip", swatch ? undefined : value);
        button.type = "button";
        button.setAttribute("aria-pressed", String(this.settings[key] === value));
        if (swatch) {
          button.style.background = value;
          button.setAttribute("aria-label", `Accent ${value}`);
        }
        button.addEventListener("click", () => this.update({ [key]: value } as Partial<Settings>));
        box.appendChild(button);
      }
      return box;
    };
    this.controls.replaceChildren(
      group("Look", "look", CHOICES.look),
      group("Viewport", "viewport", CHOICES.viewport),
      group("Theme", "theme", CHOICES.theme),
      group("Mode", "mode", CHOICES.mode),
      group("Side", "side", CHOICES.side),
      group("Host page", "host", CHOICES.host),
      group("Accent", "accent", ACCENTS, true),
      group("Font", "font", CHOICES.font),
      group("Launcher", "launcher", CHOICES.launcher),
      group("Icon", "icon", CHOICES.icon),
      group("Header", "header", CHOICES.header),
      group("Messages", "messages", CHOICES.messages),
      group("Density", "density", CHOICES.density),
      group("Shadow", "shadow", CHOICES.shadow),
      group("Conversation", "chat", CHOICES.chat),
      group("State", "state", CHOICES.state),
    );
  }

  private update(change: Partial<Settings>): void {
    const custom = Object.keys(change).some((key) => LOOK_KEYS.includes(key as keyof Settings));
    this.settings = { ...this.settings, ...change, ...(custom ? { look: "custom" as const } : {}) };
    const url = new URL(this.doc.location.href);
    for (const [key, value] of Object.entries(this.settings)) url.searchParams.set(key, value);
    try {
      this.doc.defaultView?.history.replaceState(null, "", url);
    } catch {
      // file:// pages may refuse; the toggles still work.
    }
    this.render();
  }

  private render(): void {
    this.renderControls();
    this.doc.documentElement.dataset.host = this.settings.host;
    this.unmount();
    // A phone shows the chat full screen in a 320px frame, as the loader does there.
    const phone = this.settings.viewport === "phone";
    const frame =
      this.settings.mode === "bubble" && !phone
        ? this.startLoader()
        : this.slot.appendChild(this.el("iframe", phone ? "pv-inline pv-phone" : "pv-inline"));
    frame.title = "Chat assistant";
    frame.addEventListener("load", () => this.mount(frame), { once: true });
    frame.srcdoc = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>${widgetCss}</style></head><body></body></html>`;
  }

  // The real loader builds and sizes the bubble frame.
  private startLoader(): HTMLIFrameElement {
    // No fixed position: the loader follows the side the widget reports.
    this.loader = new Loader({ botId: "preview", chatOrigin: CHAT_ORIGIN, position: null });
    const frame = this.loader.start();
    if (!frame) throw new Error("loader did not start");
    frame.removeAttribute("loading");
    return frame;
  }

  // The default look sends only what any bot has: a title, a placeholder, the
  // theme and position, and starter questions, so Margin's defaults show.
  private look(): BotLook {
    const s = this.settings;
    const common: BotLook = {
      title: "Fieldline Assistant",
      theme: s.theme,
      bubble_position: s.side,
      placeholder: "Ask about gateways, protocols or deployment",
      starter_questions: ["Which protocols are supported?", "Show me the FL-400 ports", "How long is the buffer?"],
    };
    if (s.look === "default") return common;
    return {
      ...common,
      colors: { accent: s.accent, background: "#FFFFFF", text: "#1C2030" },
      typography: { font: s.font },
      shape: { message_style: s.messages, density: s.density, shadow: s.shadow },
      header: { style: s.header, subtitle: "Usually replies in seconds" },
      launcher: {
        shape: s.launcher,
        icon: s.icon,
        label: "Ask Fieldline",
        teaser: "Sizing a gateway? I can help you pick one.",
        teaser_delay_s: 2,
      },
    };
  }

  private config(): ScbConfig {
    return {
      bot_id: "preview",
      ticket: "preview-ticket",
      allowed_origins: [],
      turnstile_site_key: "preview",
      look: this.look(),
      messages: {
        greeting: "Hi! I can answer questions about Fieldline gateways, protocols and deployment.",
        privacy_notice: "Messages and your IP address are logged to run and protect this chat.",
      },
      max_message_chars: 500,
    };
  }

  private mount(frame: HTMLIFrameElement): void {
    const win = frame.contentWindow;
    const doc = frame.contentDocument;
    if (!win || !doc) return;
    const backend = new MockBackend(this.image, this.settings.state);
    backend.installTurnstile(win);
    const config = this.config();
    const controller = new ChatController(
      config,
      new ChatApi("", backend.fetch),
      new SessionManager(config.bot_id, null),
      new TurnstileGate(config.turnstile_site_key, doc),
      this.bridge(frame),
      undefined,
      undefined,
      backend,
    );
    const host = doc.body.appendChild(doc.createElement("div"));
    this.panel = new ChatPanel(host, config, this.settings.mode, controller.panelEvents());
    controller.bind(this.panel);
    controller.start();
    if (this.settings.chat === "empty") return;
    this.panel.addMessage("user", "Which industrial protocols does the FL-400 support?");
    this.panel.addMessage(
      "bot",
      "The FL-400 speaks Modbus TCP and RTU, OPC UA (client and server) and MQTT out of the box. PROFINET is a licensed add-on. Full list in the datasheet: https://fieldline.example/fl-400/datasheet",
      [this.image],
    );
    this.panel.addMessage("user", "What's the default admin password?");
    this.panel.addMessage("bot", "That's not something I can go into here. Our team at sales@fieldline.example can help with that.");
    if (this.settings.mode === "bubble") this.panel.open();
  }

  // Hands the widget's postMessage calls to the loader as if they came from
  // the chat origin, which a srcdoc frame cannot really be.
  private bridge(frame: HTMLIFrameElement): HostBridge {
    if (this.settings.mode === "panel" || this.settings.viewport === "phone") return new HostBridge(null);
    const view = this.doc.defaultView;
    const parent = {
      postMessage: (data: unknown) =>
        view?.dispatchEvent(new MessageEvent("message", { data, origin: CHAT_ORIGIN, source: frame.contentWindow })),
    };
    return new HostBridge(CHAT_ORIGIN, { parent, addEventListener: () => undefined } as unknown as Window);
  }

  private unmount(): void {
    this.panel?.destroy();
    this.panel = null;
    this.loader?.stop();
    this.loader = null;
    this.slot.replaceChildren();
  }
}

const PAGE_CSS = `
:root { color-scheme: light; --pv-bg: #f6f7f9; --pv-text: #0f172a; --pv-muted: #475569; --pv-card: #fff; --pv-line: #e2e8f0; }
:root[data-host="dark"] { color-scheme: dark; --pv-bg: #0b1220; --pv-text: #e2e8f0; --pv-muted: #94a3b8; --pv-card: #111a2e; --pv-line: #1e293b; }
body { margin: 0; min-height: 100vh; background: var(--pv-bg); color: var(--pv-text); font: 15px/1.5 system-ui, sans-serif; }
.pv-main { max-width: 960px; margin: 0 auto; padding: 24px 20px 140px; }
.pv-controls { display: flex; flex-wrap: wrap; gap: 10px 22px; padding: 12px 14px; border: 1px solid var(--pv-line); border-radius: 12px; background: var(--pv-card); }
.pv-group { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.pv-label { font-size: 12px; color: var(--pv-muted); margin-right: 2px; }
.pv-chip { font: inherit; font-size: 13px; padding: 4px 10px; border-radius: 999px; border: 1px solid var(--pv-line); background: transparent; color: inherit; cursor: pointer; }
.pv-chip[aria-pressed="true"] { background: var(--pv-text); color: var(--pv-bg); border-color: var(--pv-text); }
.pv-swatch { width: 22px; height: 22px; border-radius: 50%; border: 2px solid var(--pv-card); box-shadow: 0 0 0 1px var(--pv-line); cursor: pointer; padding: 0; }
.pv-swatch[aria-pressed="true"] { box-shadow: 0 0 0 2px var(--pv-text); }
.pv-hero { padding: 56px 0 32px; max-width: 34em; }
.pv-hero h1 { font-size: 40px; line-height: 1.1; margin: 6px 0 14px; letter-spacing: -0.02em; }
.pv-kicker { margin: 0; font-weight: 600; color: var(--pv-muted); }
.pv-lede { margin: 0; color: var(--pv-muted); font-size: 17px; }
.pv-inline { display: block; width: 380px; max-width: 100%; height: 600px; border: 1px solid var(--pv-line); border-radius: 16px; overflow: hidden; }
.pv-phone { width: 320px; height: 568px; border-radius: 24px; border-width: 8px; border-color: var(--pv-text); }
`;

new PreviewStage(document);
