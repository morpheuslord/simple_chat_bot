import { MessageRenderer } from "./MessageRenderer";
import type { ReplyImage, Role, ScbConfig, Theme } from "./types";

const COLOR_PATTERN = /^(#[0-9a-f]{3,8}|(?:rgb|hsl)a?\([0-9.,%\s/]+\)|[a-z]{3,20})$/i;
const THEMES: readonly Theme[] = ["light", "dark", "auto"];
const SVG_NS = "http://www.w3.org/2000/svg";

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
  private readonly typing: HTMLElement;
  private readonly renderer: MessageRenderer;
  private lightbox: HTMLElement | null = null;
  private opened: boolean;
  private blocked = false;
  private busy = false;

  constructor(
    private readonly host: HTMLElement,
    private readonly config: ScbConfig,
    private readonly mode: PanelMode,
    private readonly events: PanelEvents,
    private readonly doc: Document = host.ownerDocument,
  ) {
    this.renderer = new MessageRenderer(doc, doc.location?.origin ?? "", (img) => this.enlarge(img));
    this.opened = mode === "panel";
    this.root = this.el("div", "scb-root");
    this.root.dataset.mode = mode;
    this.applyLook();

    if (mode === "bubble") this.launcher = this.buildLauncher();
    this.panel = this.buildPanel();
    this.log = this.part(".scb-log");
    this.status = this.part(".scb-status");
    this.warning = this.part(".scb-warning");
    this.turnstile = this.part(".scb-turnstile");
    this.input = this.part("textarea");
    this.sendButton = this.part(".scb-send");
    this.typing = this.buildTyping();

    if (this.launcher) this.root.appendChild(this.launcher);
    this.root.appendChild(this.panel);
    this.host.replaceChildren(this.root);
    this.syncVisibility();
    this.doc.addEventListener("keydown", this.onKeydown);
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

  // Look values are validated before they reach CSS or the DOM.
  private applyLook(): void {
    const look = this.config.look ?? {};
    const theme = THEMES.includes(look.theme as Theme) ? (look.theme as Theme) : "auto";
    this.root.dataset.theme = theme;
    const colors = look.colors ?? {};
    const vars: [string, unknown][] = [
      ["--scb-accent", colors.accent],
      ["--scb-bg", colors.background],
      ["--scb-text", colors.text],
    ];
    for (const [name, value] of vars) {
      if (typeof value === "string" && COLOR_PATTERN.test(value.trim())) {
        this.root.style.setProperty(name, value.trim());
      }
    }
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

  private buildLauncher(): HTMLButtonElement {
    const button = this.el("button", "scb-launcher");
    button.type = "button";
    button.setAttribute("aria-label", `Open chat: ${this.title()}`);
    button.setAttribute("aria-expanded", "false");
    const icon = this.bubbleIconUrl();
    if (icon) {
      const img = this.el("img");
      img.src = icon;
      img.alt = "";
      button.appendChild(img);
    } else {
      const svg = this.doc.createElementNS(SVG_NS, "svg");
      svg.setAttribute("viewBox", "0 0 24 24");
      svg.setAttribute("aria-hidden", "true");
      const path = this.doc.createElementNS(SVG_NS, "path");
      path.setAttribute("d", "M4 4h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z");
      path.setAttribute("fill", "currentColor");
      svg.appendChild(path);
      button.appendChild(svg);
    }
    button.addEventListener("click", () => this.open());
    return button;
  }

  private buildPanel(): HTMLElement {
    const panel = this.el("section", "scb-panel");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", this.title());

    const header = this.el("header", "scb-header");
    const logo = this.logoUrl();
    if (logo) {
      const img = this.el("img", "scb-logo");
      img.src = logo;
      img.alt = "";
      header.appendChild(img);
    }
    header.appendChild(this.el("h1", "scb-title", this.title()));
    if (this.mode === "bubble") {
      const close = this.el("button", "scb-close", "×");
      close.type = "button";
      close.setAttribute("aria-label", "Close chat");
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

    const form = this.el("form", "scb-form");
    const input = this.el("textarea", "scb-input");
    input.rows = 1;
    input.placeholder = this.placeholder();
    input.setAttribute("aria-label", "Your message");
    input.autocomplete = "off";
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        this.submit();
      }
    });
    const send = this.el("button", "scb-send", "Send");
    send.type = "submit";
    form.append(input, send);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      this.submit();
    });
    panel.appendChild(form);

    const notice = this.config.messages?.privacy_notice;
    if (typeof notice === "string" && notice.trim() !== "") {
      panel.appendChild(this.el("p", "scb-privacy", notice.slice(0, 400)));
    }
    return panel;
  }

  private placeholder(): string {
    const p = this.config.look?.placeholder;
    return typeof p === "string" && p.trim() !== "" ? p.slice(0, 80) : "Type your question";
  }

  private buildTyping(): HTMLElement {
    const row = this.el("div", "scb-msg scb-bot scb-typing");
    row.setAttribute("role", "status");
    row.setAttribute("aria-label", "The assistant is typing");
    const bubble = this.el("div", "scb-bubble");
    for (let i = 0; i < 3; i += 1) bubble.appendChild(this.el("span", "scb-dot"));
    row.appendChild(bubble);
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
    this.syncVisibility();
    this.events.onOpen();
    this.focusInput();
  }

  close(): void {
    if (!this.opened || this.mode !== "bubble") return;
    this.opened = false;
    this.closeLightbox();
    this.syncVisibility();
    this.events.onClose();
    this.launcher?.focus();
  }

  private syncVisibility(): void {
    this.panel.hidden = !this.opened;
    if (this.launcher) {
      this.launcher.hidden = this.opened;
      this.launcher.setAttribute("aria-expanded", String(this.opened));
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

  private applyInputState(): void {
    this.input.disabled = this.blocked;
    this.sendButton.disabled = this.blocked || this.busy;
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
    const close = this.el("button", "scb-lightbox-close", "×");
    close.type = "button";
    close.setAttribute("aria-label", "Close image");
    close.addEventListener("click", () => this.closeLightbox());
    overlay.appendChild(close);
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) this.closeLightbox();
    });
    this.lightbox = overlay;
    this.root.appendChild(overlay);
    close.focus();
  }

  private closeLightbox(): void {
    this.lightbox?.remove();
    this.lightbox = null;
  }

  destroy(): void {
    this.doc.removeEventListener("keydown", this.onKeydown);
    this.host.replaceChildren();
  }
}
