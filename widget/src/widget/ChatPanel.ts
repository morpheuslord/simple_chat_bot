import { solidMark } from "./Brand";
import { Look } from "./Look";
import { DiagramRenderer, type DiagramTheme } from "./DiagramRenderer";
import { MessageRenderer } from "./MessageRenderer";
import { Color, Palette, type Scheme } from "./Palette";
import type { FrameLayout, LauncherIcon, ReplyImage, Role, ScbConfig, Theme } from "./types";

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

// Small 24x24 icons. The "chat" icon is the Margin mark from Brand.ts.
type IconPart = { d: string; kind: "fill" | "stroke" };
const ICONS: Record<Exclude<LauncherIcon, "chat"> | "close" | "send", IconPart[]> = {
  sparkle: [
    {
      d: "M10.5 4l1.6 4.6a3 3 0 0 0 1.8 1.8l4.6 1.6-4.6 1.6a3 3 0 0 0-1.8 1.8L10.5 20l-1.6-4.6a3 3 0 0 0-1.8-1.8L2.5 12l4.6-1.6a3 3 0 0 0 1.8-1.8Z",
      kind: "fill",
    },
    { d: "M18.5 2.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7Z", kind: "fill" },
  ],
  help: [
    { d: "M12 3.25a8.75 8.75 0 1 1 0 17.5a8.75 8.75 0 1 1 0-17.5Z", kind: "stroke" },
    { d: "M9.6 9.6a2.45 2.45 0 0 1 4.8.7c0 1.6-2.4 2-2.4 3.5", kind: "stroke" },
    { d: "M10.85 17a1.15 1.15 0 1 0 2.3 0a1.15 1.15 0 1 0-2.3 0Z", kind: "fill" },
  ],
  headset: [
    { d: "M4.75 14v-2a7.25 7.25 0 0 1 14.5 0v2", kind: "stroke" },
    { d: "M3.5 14.5A2 2 0 0 1 5.5 12.5h1.5v6H5.5a2 2 0 0 1-2-2Z", kind: "fill" },
    { d: "M20.5 14.5a2 2 0 0 0-2-2H17v6h1.5a2 2 0 0 0 2-2Z", kind: "fill" },
    { d: "M18.5 18.5c0 1.3-1.6 2.25-4.25 2.25", kind: "stroke" },
  ],
  close: [{ d: "M6.5 6.5l11 11M17.5 6.5l-11 11", kind: "stroke" }],
  send: [{ d: "M4.4 19.3 20.3 12 4.4 4.7l1.8 6.1 7.3 1.2-7.3 1.2z", kind: "fill" }],
};

export interface PanelEvents {
  onSend(text: string): void;
  onOpen(): void;
  onClose(): void;
  // The bubble frame on the host page needs to change size.
  onLayout(frame: FrameLayout): void;
  onTeaserDismiss(): void;
}

export type PanelMode = "bubble" | "panel";

// A button inside a notice, such as "Try again".
export interface NoticeAction {
  label: string;
  run(): void;
}

export type NoticeTone = "info" | "warn";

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
  private readonly look: Look;
  // The palette's current custom properties, which diagrams are drawn with.
  private tokens: Record<string, string> = {};
  private lightbox: HTMLElement | null = null;
  // What had focus before the image preview opened, to give it back on close.
  private lightboxOpener: HTMLElement | null = null;
  private starters: HTMLElement | null = null;
  private teaser: HTMLElement | null = null;
  private teaserTimer: ReturnType<typeof setTimeout> | null = null;
  // The "still working" line shown under a slow answer.
  private slow: HTMLElement | null = null;
  // The last frame sent to the host page, so unchanged sizes are not resent.
  private lastFrame = "";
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
      config.diagrams === false ? null : new DiagramRenderer(doc, () => this.diagramTheme(), (f) => this.diagramDrawn(f)),
    );
    this.opened = mode === "panel";
    this.look = new Look(config.look);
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

  // Look values are validated before they reach CSS or the DOM. Sizes and
  // variants come from Look as whole pixels and fixed keywords. The bot's
  // colours feed a Palette that derives every other shade and picks text
  // colours that keep 4.5:1 contrast, whatever the owner chose.
  private applyLook(): void {
    const look = this.config.look ?? {};
    const theme = THEMES.includes(look.theme as Theme) ? (look.theme as Theme) : "auto";
    this.root.dataset.theme = theme;
    Object.assign(this.root.dataset, this.look.attributes());
    const scheme: Scheme = theme === "auto" ? (this.schemeQuery?.matches ? "dark" : "light") : theme;
    this.root.dataset.scheme = scheme;
    const colors = look.colors ?? {};
    const palette = new Palette(
      {
        accent: this.color(colors.accent),
        background: this.color(colors.background),
        text: this.color(colors.text),
        userBubble: this.color(colors.user_bubble),
        botBubble: this.color(colors.bot_bubble),
        headerBackground: this.color(colors.header_background),
      },
      scheme,
    );
    this.tokens = palette.tokens();
    const values = { ...this.look.vars(), ...this.tokens };
    for (const [name, value] of Object.entries(values)) this.root.style.setProperty(name, value);
  }

  private readonly onSchemeChange = (): void => this.applyLook();

  // Diagrams sit in the bot bubble, so they take its colours. A drawing keeps
  // the colours it was made with; they all pass contrast on that bubble. The
  // fallbacks are Margin's light defaults, the same as widget.css.
  private diagramTheme(): DiagramTheme {
    const t = this.tokens;
    const flat = this.root.dataset.messages === "flat";
    const surface = t["--scb-bg"] ?? "#ffffff";
    const sunken = t["--scb-bot"] ?? "#f3f4f8";
    const font = this.doc.defaultView?.getComputedStyle(this.root).fontFamily ?? "";
    return {
      dark: this.root.dataset.scheme === "dark",
      background: flat ? surface : sunken,
      node: flat ? sunken : surface,
      text: t["--scb-bot-text"] ?? "#1c2030",
      border: t["--scb-focus"] ?? "#3341d6",
      line: t["--scb-muted"] ?? "#5d6377",
      fontFamily: font || "ui-sans-serif, system-ui, sans-serif",
    };
  }

  // A drawing is taller than its text, so keep the newest message in view.
  private diagramDrawn(figure: HTMLElement): void {
    const row = figure.closest(".scb-msg");
    if (row && row === this.log.lastElementChild) this.log.scrollTop = this.log.scrollHeight;
  }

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

  private icon(name: keyof typeof ICONS | "chat", className: string): SVGSVGElement {
    if (name === "chat") {
      const mark = solidMark(this.doc, className);
      mark.dataset.icon = name;
      return mark;
    }
    const svg = this.doc.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    svg.setAttribute("class", className);
    svg.dataset.icon = name;
    for (const part of ICONS[name]) {
      const path = this.doc.createElementNS(SVG_NS, "path");
      path.setAttribute("d", part.d);
      path.setAttribute("class", `scb-i-${part.kind}`);
      svg.appendChild(path);
    }
    return svg;
  }

  // The bot's logo, or the Margin solid mark drawn straight on the panel.
  private avatar(large: boolean): HTMLElement {
    const logo = this.logoUrl();
    const box = this.el("span", `scb-avatar${large ? " scb-avatar-lg" : ""}${logo ? "" : " scb-avatar-brand"}`);
    box.setAttribute("aria-hidden", "true");
    if (logo) {
      const img = this.el("img", large ? "scb-logo" : undefined);
      img.src = logo;
      img.alt = "";
      box.appendChild(img);
    } else {
      box.appendChild(this.icon("chat", "scb-avatar-mark"));
    }
    return box;
  }

  // A button that opens the chat and turns into a close button while the
  // chat is open. It shows the bot's bubble icon when one is set, else the
  // chosen icon; a pill also carries a short label while the chat is closed.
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
      button.appendChild(this.icon(this.look.icon, "scb-launcher-open"));
    }
    button.appendChild(this.icon("close", "scb-launcher-close"));
    if (this.look.labelled) {
      button.dataset.labelled = "";
      button.appendChild(this.el("span", "scb-launcher-label", this.look.label));
    }
    button.addEventListener("click", () => (this.opened ? this.close() : this.open()));
    return button;
  }

  private buildPanel(): HTMLElement {
    const panel = this.el("section", "scb-panel");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", this.title());

    const header = this.el("header", "scb-header");
    const heading = this.el("div", "scb-heading");
    heading.appendChild(this.el("h1", "scb-title", this.title()));
    if (this.look.subtitle) {
      const presence = this.el("p", "scb-presence");
      presence.append(this.el("span", "scb-presence-dot"), this.look.subtitle);
      heading.appendChild(presence);
    }
    if (this.look.showAvatar) header.appendChild(this.avatar(true));
    header.appendChild(heading);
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

  // Sends what is typed, or a starter question; either way through the
  // controller, so every check a typed message gets still applies.
  private submit(text: string = this.input.value): void {
    if (this.blocked || this.busy) return;
    if (text.trim() === "") return;
    this.events.onSend(text);
  }

  private readonly onKeydown = (e: KeyboardEvent): void => {
    if (e.key === "Tab" && this.lightbox) {
      // The preview is modal and its close button is its only control.
      e.preventDefault();
      this.lightbox.querySelector<HTMLElement>(".scb-lightbox-close")?.focus();
      return;
    }
    if (e.key !== "Escape") return;
    if (this.lightbox) this.closeLightbox(true);
    else if (this.mode === "bubble" && this.opened) this.close();
  };

  // Suggested questions under the greeting, until the visitor asks something.
  offerStarters(): void {
    if (this.starters || this.blocked || this.look.starters.length === 0) return;
    const group = this.el("div", "scb-starters");
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", "Suggested questions");
    for (const question of this.look.starters) {
      const chip = this.el("button", "scb-starter", question);
      chip.type = "button";
      chip.addEventListener("click", () => this.submit(question));
      group.appendChild(chip);
    }
    this.starters = group;
    this.log.appendChild(group);
    this.applyInputState();
  }

  private dropStarters(): void {
    this.starters?.remove();
    this.starters = null;
  }

  // The teaser pops up beside the closed launcher after the bot's delay.
  scheduleTeaser(): void {
    if (this.mode !== "bubble" || !this.look.hasTeaser || this.opened || this.teaser || this.teaserTimer) return;
    this.teaserTimer = setTimeout(() => {
      this.teaserTimer = null;
      if (!this.opened) this.showTeaser();
    }, this.look.teaserDelayMs);
  }

  private showTeaser(): void {
    const box = this.el("div", "scb-teaser");
    box.setAttribute("role", "status");
    const text = this.el("button", "scb-teaser-text", this.look.teaser);
    text.type = "button";
    text.addEventListener("click", () => this.open());
    const close = this.el("button", "scb-teaser-close");
    close.type = "button";
    close.setAttribute("aria-label", "Dismiss");
    close.appendChild(this.icon("close", "scb-close-icon"));
    close.addEventListener("click", () => this.hideTeaser(true));
    box.append(text, close);
    this.teaser = box;
    this.root.appendChild(box);
    this.syncVisibility();
  }

  private hideTeaser(dismissed: boolean): void {
    if (this.teaserTimer) clearTimeout(this.teaserTimer);
    this.teaserTimer = null;
    if (!this.teaser) return;
    this.teaser.remove();
    this.teaser = null;
    this.syncVisibility();
    if (dismissed) {
      this.events.onTeaserDismiss();
      this.launcher?.focus();
    }
  }

  // The frame the host page should give us right now.
  frame(): FrameLayout {
    const width = this.launcher?.getBoundingClientRect().width ?? 0;
    return this.look.frame(width, this.teaser !== null);
  }

  private reportLayout(): void {
    if (this.mode !== "bubble") return;
    const frame = this.frame();
    const key = JSON.stringify(frame);
    if (key === this.lastFrame) return;
    this.lastFrame = key;
    this.events.onLayout(frame);
  }

  // View controls used by the controller

  isOpen(): boolean {
    return this.opened;
  }

  open(): void {
    if (this.opened) return;
    this.opened = true;
    this.hideTeaser(false);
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
    this.reportLayout();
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

  // The starter questions stay last until the visitor's first message.
  addMessage(role: Role, text: string, images: readonly ReplyImage[] = []): void {
    this.typing.remove();
    this.setSlow(null);
    if (role === "user") this.dropStarters();
    this.log.appendChild(this.renderer.renderMessage(role, text, images));
    if (this.starters) this.log.appendChild(this.starters);
    this.log.scrollTop = this.log.scrollHeight;
  }

  showTyping(on: boolean): void {
    if (on) {
      this.log.appendChild(this.typing);
      this.log.scrollTop = this.log.scrollHeight;
    } else {
      this.typing.remove();
      this.setSlow(null);
    }
  }

  setBusy(busy: boolean): void {
    this.busy = busy;
    this.root.classList.toggle("scb-busy", busy);
    this.log.setAttribute("aria-busy", String(busy));
    this.applyInputState();
  }

  // A blocked visitor can no longer type until the block is lifted.
  setBlocked(blocked: boolean): void {
    this.blocked = blocked;
    if (blocked) this.dropStarters();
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
    for (const chip of this.starters?.querySelectorAll("button") ?? []) chip.disabled = this.blocked || this.busy;
    this.fitInput();
  }

  // Grows the input with its content; before it is laid out, CSS decides.
  private fitInput(): void {
    const style = this.input.style;
    style.height = "auto";
    const needed = this.input.scrollHeight;
    style.height = needed > 0 ? `${Math.min(needed, MAX_INPUT_PX)}px` : "";
  }

  // Adds a notice to the conversation: what went wrong and, with an action,
  // the one thing the visitor can do about it. Returns the row so the caller
  // can take it away once it no longer holds.
  addNotice(text: string, tone: NoticeTone = "info", action: NoticeAction | null = null): HTMLElement {
    this.typing.remove();
    this.setSlow(null);
    const row = this.renderer.renderMessage("system", "");
    row.classList.add("scb-notice");
    row.dataset.tone = tone;
    const bubble = row.querySelector(".scb-bubble") ?? row;
    bubble.replaceChildren(this.el("span", "scb-notice-text", text));
    if (action) {
      const button = this.el("button", "scb-notice-action", action.label);
      button.type = "button";
      button.addEventListener("click", () => {
        button.disabled = true;
        action.run();
      });
      bubble.appendChild(button);
    }
    this.log.appendChild(row);
    if (this.starters) this.log.appendChild(this.starters);
    this.log.scrollTop = this.log.scrollHeight;
    return row;
  }

  // The notice for a visitor whose chat is paused: what happened and when to
  // come back, then the reference code to quote to the site owner, if any.
  // It sits in the log, whose polite live region reads it out like any notice.
  addPausedNotice(text: string, reference: string | null, referenceLead: string): HTMLElement {
    const row = this.addNotice(text, "warn");
    row.classList.add("scb-paused");
    if (reference) {
      const line = this.el("span", "scb-ref-line", `${referenceLead} `);
      const code = this.el("code", "scb-ref", reference);
      code.setAttribute("dir", "ltr");
      line.appendChild(code);
      (row.querySelector(".scb-bubble") ?? row).appendChild(line);
    }
    return row;
  }

  // A calm line under the typing dots while an answer takes a while.
  setSlow(text: string | null): void {
    if (text === null || !this.typing.isConnected) {
      this.slow?.remove();
      this.slow = null;
      return;
    }
    if (!this.slow) {
      this.slow = this.el("p", "scb-slow");
      this.slow.setAttribute("role", "status");
    }
    this.slow.textContent = text;
    this.typing.after(this.slow);
    this.log.scrollTop = this.log.scrollHeight;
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
    const active = this.doc.activeElement as HTMLElement | null;
    this.lightboxOpener = active && this.panel.contains(active) ? active : null;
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
    close.addEventListener("click", () => this.closeLightbox(true));
    overlay.appendChild(close);
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) this.closeLightbox(true);
    });
    this.lightbox = overlay;
    this.panel.appendChild(overlay);
    close.focus();
  }

  // Pass true when the visitor closed it, so focus goes back to the image
  // they opened instead of being lost with the removed preview.
  private closeLightbox(refocus = false): void {
    if (!this.lightbox) return;
    this.lightbox.remove();
    this.lightbox = null;
    const opener = this.lightboxOpener;
    this.lightboxOpener = null;
    if (refocus && opener?.isConnected) opener.focus();
  }

  destroy(): void {
    this.stopLeaving();
    this.hideTeaser(false);
    this.doc.removeEventListener("keydown", this.onKeydown);
    this.schemeQuery?.removeEventListener("change", this.onSchemeChange);
    this.host.replaceChildren();
  }
}
