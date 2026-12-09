import { MessageRenderer } from "./MessageRenderer";
import { Color, Palette, type Scheme } from "./Palette";
import type { ReplyImage, Role, ScbConfig, Theme } from "./types";

const COLOR_PATTERN = /^(#[0-9a-f]{3,8}|(?:rgb|hsl)a?\([0-9.,%\s/]+\)|[a-z]{3,20})$/i;
const THEMES: readonly Theme[] = ["light", "dark", "auto"];
const SVG_NS = "http://www.w3.org/2000/svg";
// How long the panel takes to fold back into the launcher.
const LEAVE_MS = 170;
// The input grows with its text up to about five lines, then scrolls.
const MAX_INPUT_PX = 132;
// The character counter shows once this share of the limit is used.
const COUNTER_FROM = 0.8;
// Phones get the full-screen layout; the loader goes full screen there too.
const COMPACT_SCREEN_PX = 520;

// Small 24x24 icons. "cut" parts take the accent colour so they read as holes.
type IconPart = { d: string; kind: "fill" | "stroke" | "cut" };
const dot = (cx: number): IconPart => ({ d: `M${cx - 1.2} 11a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0-2.4 0Z`, kind: "cut" });
const ICONS: Record<"chat" | "close" | "send", IconPart[]> = {
  chat: [
    {
      d: "M12 3.5c4.97 0 9 3.36 9 7.5s-4.03 7.5-9 7.5c-.98 0-1.93-.13-2.82-.37L4.5 20.5l1.13-3.73C4 15.42 3 13.3 3 11c0-4.14 4.03-7.5 9-7.5Z",
      kind: "fill",
    },
    dot(8),
    dot(12),
    dot(16),
  ],
  close: [{ d: "M6.5 6.5l11 11M17.5 6.5l-11 11", kind: "stroke" }],
  send: [{ d: "M4.4 19.3 20.3 12 4.4 4.7l1.8 6.1 7.3 1.2-7.3 1.2z", kind: "fill" }],
};

export interface PanelEvents {
  onSend(text: string): void;
  onOpen(): void;
  onClose(): void;
}

export type PanelMode = "bubble" | "panel";

// The chat view. It owns the DOM only; the logic lives in ChatController.
export class ChatPanel {
  private readonly root: HTMLElement;
  private readonly launcher: HTMLButtonElement | null = null;
  private readonly panel: HTMLElement;
  private readonly log: HTMLElement;
  private readonly status: HTMLElement;
  private readonly warning: HTMLElement;
  private readonly turnstile: HTMLElement;
  private readonly input: HTMLTextAreaElement;
  private readonly sendButton: HTMLButtonElement;
  private readonly counter: HTMLElement;
  private readonly typing: HTMLElement;
  private readonly renderer: MessageRenderer;
  private readonly schemeQuery: MediaQueryList | null;
  private lightbox: HTMLElement | null = null;
  private opened: boolean;
  private blocked = false;
  private busy = false;
  // Set while the panel plays its closing animation.
  private leaveTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly host: HTMLElement,
    private readonly config: ScbConfig,
    private readonly mode: PanelMode,
    private readonly events: PanelEvents,
    private readonly doc: Document = host.ownerDocument,
  ) {
    this.renderer = new MessageRenderer(
      doc,
      doc.location?.origin ?? "",
      (img) => this.enlarge(img),
      () => this.avatar(false),
    );
    this.opened = mode === "panel";
    this.root = this.el("div", "scb-root");
    this.root.dataset.mode = mode;
    this.schemeQuery = this.media("(prefers-color-scheme: dark)");
    this.applyLook();

    if (mode === "bubble") this.launcher = this.buildLauncher();
    this.panel = this.buildPanel();
    this.log = this.part(".scb-log");
    this.status = this.part(".scb-status");
    this.warning = this.part(".scb-warning");
    this.turnstile = this.part(".scb-turnstile");
    this.input = this.part("textarea");
    this.sendButton = this.part(".scb-send");
    this.counter = this.part(".scb-count");
    this.typing = this.buildTyping();

    this.root.appendChild(this.panel);
    if (this.launcher) this.root.appendChild(this.launcher);
    this.host.replaceChildren(this.root);
    this.syncVisibility();
    this.applyInputState();
    this.doc.addEventListener("keydown", this.onKeydown);
    this.schemeQuery?.addEventListener("change", this.onSchemeChange);
  }

  private el<K extends keyof HTMLElementTagNameMap>(
    tag: K,
    className?: string,
    text?: string,
  ): HTMLElementTagNameMap[K] {
    const node = this.doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  private part<T extends HTMLElement>(selector: string): T {
    const node = this.panel.querySelector<T>(selector);
    if (!node) throw new Error(`missing ${selector}`);
    return node;
  }

  private media(query: string): MediaQueryList | null {
    const win = this.doc.defaultView;
    return win && typeof win.matchMedia === "function" ? win.matchMedia(query) : null;
  }

  // Animations only run where the browser can tell us motion is welcome.
  private animated(): boolean {
    const reduce = this.media("(prefers-reduced-motion: reduce)");
    return reduce !== null && !reduce.matches;
  }

  private compact(): boolean {
    const width = this.doc.defaultView?.screen?.width ?? 0;
    return this.mode === "bubble" && width > 0 && width <= COMPACT_SCREEN_PX;
  }

  // Look values are validated before they reach CSS or the DOM. The bot's
  // colours feed a Palette that derives every other shade and picks text
  // colours that keep 4.5:1 contrast, whatever the owner chose.
  private applyLook(): void {
    const look = this.config.look ?? {};
    const theme = THEMES.includes(look.theme as Theme) ? (look.theme as Theme) : "auto";
    this.root.dataset.theme = theme;
    this.root.dataset.side = look.bubble_position === "left" ? "left" : "right";
    const scheme: Scheme = theme === "auto" ? (this.schemeQuery?.matches ? "dark" : "light") : theme;
    this.root.dataset.scheme = scheme;
    const colors = look.colors ?? {};
    const palette = new Palette(
      { accent: this.color(colors.accent), background: this.color(colors.background), text: this.color(colors.text) },
      scheme,
    );
    for (const [name, value] of Object.entries(palette.tokens())) this.root.style.setProperty(name, value);
  }

  private readonly onSchemeChange = (): void => this.applyLook();

  // Accepts only plain colour values; named colours are resolved by the browser.
  private color(value: unknown): Color | null {
    if (typeof value !== "string" || !COLOR_PATTERN.test(value.trim())) return null;
    const direct = Color.parse(value);
    if (direct) return direct;
    const probe = this.el("span");
    probe.style.color = value.trim();
    if (!probe.style.color) return null;
    this.host.appendChild(probe);
    const resolved = this.doc.defaultView?.getComputedStyle(probe).color ?? "";
    probe.remove();
    return Color.parse(resolved);
  }

  private title(): string {
    const t = this.config.look?.title;
    return typeof t === "string" && t.trim() !== "" ? t.trim().slice(0, 80) : "Chat";
  }

  private logoUrl(): string | null {
    const look = this.config.look ?? {};
    const candidate =
      typeof look.logo_url === "string" && look.logo_url
        ? look.logo_url
        : look.logo_media_id
          ? `/media/${encodeURIComponent(this.config.bot_id)}/logo`
          : null;
    return candidate ? this.renderer.safeUrl(candidate) : null;
  }

  // The closed bubble shows the bot's bubble icon when one is set, else the default icon.
  private bubbleIconUrl(): string | null {
    const icon = this.config.look?.bubble_icon_url;
    return typeof icon === "string" && icon ? this.renderer.safeUrl(icon) : null;
  }

  private icon(name: keyof typeof ICONS, className: string): SVGSVGElement {
    const svg = this.doc.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    svg.setAttribute("class", className);
    for (const part of ICONS[name]) {
      const path = this.doc.createElementNS(SVG_NS, "path");
      path.setAttribute("d", part.d);
      path.setAttribute("class", `scb-i-${part.kind}`);
      svg.appendChild(path);
    }
    return svg;
  }

  // The first letter of the title, plus the next capitalised word's, e.g. "FA".
  private initials(): string {
    const letters = this.title()
      .split(/\s+/)
      .map((word) => Array.from(word).find((ch) => /[\p{L}\p{N}]/u.test(ch)) ?? "")
      .filter(Boolean);
    const second = letters.slice(1).find((ch) => /\p{Lu}/u.test(ch)) ?? "";
    return `${letters[0] ?? ""}${second}`.toUpperCase() || "?";
  }

  // The bot's logo, or a monogram drawn from the title. The letters live in a
  // data attribute that CSS shows, so they never leak into message text.
  private avatar(large: boolean): HTMLElement {
    const box = this.el("span", large ? "scb-avatar scb-avatar-lg" : "scb-avatar");
    box.setAttribute("aria-hidden", "true");
    const logo = this.logoUrl();
    if (logo) {
      const img = this.el("img", large ? "scb-logo" : undefined);
      img.src = logo;
      img.alt = "";
      box.appendChild(img);
    } else {
      box.dataset.initials = this.initials();
    }
    return box;
  }

  // A round button that opens the chat and turns into a close button while
  // the chat is open. It shows the bot's bubble icon when one is set.
  private buildLauncher(): HTMLButtonElement {
    const button = this.el("button", "scb-launcher");
    button.type = "button";
    const icon = this.bubbleIconUrl();
    if (icon) {
      const img = this.el("img", "scb-launcher-open");
      img.src = icon;
      img.alt = "";
      button.appendChild(img);
    } else {
      button.appendChild(this.icon("chat", "scb-launcher-open"));
    }
    button.appendChild(this.icon("close", "scb-launcher-close"));
    button.addEventListener("click", () => (this.opened ? this.close() : this.open()));
    return button;
  }

  private buildPanel(): HTMLElement {
    const panel = this.el("section", "scb-panel");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", this.title());

    const header = this.el("header", "scb-header");
    const heading = this.el("div", "scb-heading");
    const presence = this.el("p", "scb-presence");
    presence.append(this.el("span", "scb-presence-dot"), "Usually replies instantly");
    heading.append(this.el("h1", "scb-title", this.title()), presence);
    header.append(this.avatar(true), heading);
    if (this.mode === "bubble") {
      const close = this.el("button", "scb-close");
      close.type = "button";
      close.setAttribute("aria-label", "Close chat");
      close.appendChild(this.icon("close", "scb-close-icon"));
      close.addEventListener("click", () => this.close());
      header.appendChild(close);
    }
    panel.appendChild(header);

    const log = this.el("div", "scb-log");
    log.setAttribute("role", "log");
    log.setAttribute("aria-live", "polite");
    log.tabIndex = 0;
    log.setAttribute("aria-label", "Conversation");
    panel.appendChild(log);

    const status = this.el("div", "scb-status");
    status.setAttribute("role", "status");
    const warning = this.el("div", "scb-warning");
    warning.setAttribute("role", "alert");
    panel.append(status, warning, this.el("div", "scb-turnstile"));

    const composer = this.el("div", "scb-composer");
    const form = this.el("form", "scb-form");
    const input = this.el("textarea", "scb-input");
    input.rows = 1;
    input.placeholder = this.placeholder();
    input.setAttribute("aria-label", "Your message");
    input.setAttribute("aria-describedby", "scb-count");
    input.autocomplete = "off";
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        this.submit();
      }
    });
    input.addEventListener("input", () => this.applyInputState());
    const counter = this.el("span", "scb-count");
    counter.id = "scb-count";
    const send = this.el("button", "scb-send");
    send.type = "submit";
    send.setAttribute("aria-label", "Send message");
    send.appendChild(this.icon("send", "scb-send-icon"));
    form.append(input, counter, send);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      this.submit();
    });
    composer.appendChild(form);

    const notice = this.config.messages?.privacy_notice;
    if (typeof notice === "string" && notice.trim() !== "") {
      composer.appendChild(this.el("p", "scb-privacy", notice.slice(0, 400)));
    }
    panel.appendChild(composer);
    return panel;
  }

  private placeholder(): string {
    const p = this.config.look?.placeholder;
    return typeof p === "string" && p.trim() !== "" ? p.slice(0, 80) : "Type your question";
  }

  // The typing indicator is a bot message whose bubble holds three dots.
  private buildTyping(): HTMLElement {
    const row = this.renderer.renderMessage("bot", "");
    row.classList.add("scb-typing");
    row.setAttribute("role", "status");
    row.setAttribute("aria-label", "The assistant is typing");
    const bubble = row.querySelector(".scb-bubble");
    for (let i = 0; i < 3; i += 1) bubble?.appendChild(this.el("span", "scb-dot"));
    return row;
  }

  private submit(): void {
    if (this.blocked || this.busy) return;
    const text = this.input.value;
    if (text.trim() === "") return;
    this.events.onSend(text);
  }

  private readonly onKeydown = (e: KeyboardEvent): void => {
    if (e.key !== "Escape") return;
    if (this.lightbox) this.closeLightbox();
    else if (this.mode === "bubble" && this.opened) this.close();
  };

  // View controls used by the controller

  isOpen(): boolean {
    return this.opened;
  }

  open(): void {
    if (this.opened) return;
    this.opened = true;
    this.stopLeaving();
    this.syncVisibility();
    this.events.onOpen();
    this.focusInput();
  }

  // The panel folds back toward the launcher first; the host page is told
  // to shrink the frame only once the panel is out of sight.
  close(): void {
    if (!this.opened || this.mode !== "bubble") return;
    this.opened = false;
    this.closeLightbox();
    const finish = (): void => {
      this.leaveTimer = null;
      this.syncVisibility();
      this.events.onClose();
    };
    if (this.animated()) this.leaveTimer = setTimeout(finish, LEAVE_MS);
    this.syncVisibility();
    this.launcher?.focus();
    if (!this.leaveTimer) finish();
  }

  private stopLeaving(): void {
    if (this.leaveTimer) clearTimeout(this.leaveTimer);
    this.leaveTimer = null;
  }

  private syncVisibility(): void {
    const leaving = this.leaveTimer !== null;
    this.panel.hidden = !this.opened && !leaving;
    this.panel.classList.toggle("scb-leaving", leaving);
    this.root.dataset.open = String(this.opened);
    this.root.toggleAttribute("data-compact", this.compact());
    if (this.launcher) {
      this.launcher.setAttribute("aria-expanded", String(this.opened));
      this.launcher.setAttribute("aria-label", this.opened ? "Close chat" : `Open chat: ${this.title()}`);
    }
  }

  focusInput(): void {
    if (!this.blocked) this.input.focus();
  }

  readInput(): string {
    return this.input.value;
  }

  clearInput(): void {
    this.input.value = "";
    this.applyInputState();
  }

  addMessage(role: Role, text: string, images: readonly ReplyImage[] = []): void {
    this.typing.remove();
    this.log.appendChild(this.renderer.renderMessage(role, text, images));
    this.log.scrollTop = this.log.scrollHeight;
  }

  showTyping(on: boolean): void {
    if (on) {
      this.log.appendChild(this.typing);
      this.log.scrollTop = this.log.scrollHeight;
    } else {
      this.typing.remove();
    }
  }

  setBusy(busy: boolean): void {
    this.busy = busy;
    this.root.classList.toggle("scb-busy", busy);
    this.log.setAttribute("aria-busy", String(busy));
    this.applyInputState();
  }

  // A blocked visitor can no longer type. Pass true to lock for good.
  setBlocked(blocked: boolean): void {
    this.blocked = blocked;
    this.applyInputState();
  }

  // Send is only offered when there is something to send. Near the limit a
  // counter appears; past it, sending waits until the text is shortened.
  private applyInputState(): void {
    const text = this.input.value;
    const length = Array.from(text).length;
    const max = this.config.max_message_chars;
    const over = length > max;
    this.input.disabled = this.blocked;
    this.sendButton.disabled = this.blocked || this.busy || over || text.trim() === "";
    this.counter.hidden = length < max * COUNTER_FROM;
    this.counter.textContent = `${length} / ${max}`;
    this.counter.classList.toggle("scb-over", over);
    this.fitInput();
  }

  // Grows the input with its content; before it is laid out, CSS decides.
  private fitInput(): void {
    const style = this.input.style;
    style.height = "auto";
    const needed = this.input.scrollHeight;
    style.height = needed > 0 ? `${Math.min(needed, MAX_INPUT_PX)}px` : "";
  }

  setStatus(text: string | null): void {
    this.status.textContent = text ?? "";
  }

  setWarning(text: string | null): void {
    this.warning.textContent = text ?? "";
  }

  turnstileContainer(): HTMLElement {
    return this.turnstile;
  }

  private enlarge(image: ReplyImage): void {
    this.closeLightbox();
    const overlay = this.el("div", "scb-lightbox");
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", image.caption ?? "Image preview");
    const img = this.el("img");
    img.src = image.url;
    img.alt = image.caption ?? "Image";
    img.referrerPolicy = "no-referrer";
    overlay.appendChild(img);
    if (image.caption) overlay.appendChild(this.el("p", "scb-lightbox-caption", image.caption));
    const close = this.el("button", "scb-lightbox-close");
    close.type = "button";
    close.setAttribute("aria-label", "Close image");
    close.appendChild(this.icon("close", "scb-close-icon"));
    close.addEventListener("click", () => this.closeLightbox());
    overlay.appendChild(close);
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) this.closeLightbox();
    });
    this.lightbox = overlay;
    this.panel.appendChild(overlay);
    close.focus();
  }

  private closeLightbox(): void {
    this.lightbox?.remove();
    this.lightbox = null;
  }

  destroy(): void {
    this.stopLeaving();
    this.doc.removeEventListener("keydown", this.onKeydown);
    this.schemeQuery?.removeEventListener("change", this.onSchemeChange);
    this.host.replaceChildren();
  }
}
