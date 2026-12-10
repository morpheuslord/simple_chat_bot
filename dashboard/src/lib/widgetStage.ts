/*
 * The bot editor's live preview runs the real chat widget, not a copy of it.
 * This is the only dashboard module that imports widget code: ChatPanel draws
 * the chat, Palette derives the colours, and widget.css is inlined into a
 * srcdoc iframe so its page-level rules stay out of the dashboard.
 */
import widgetCss from "../../../widget/src/widget/widget.css?inline";
import { ChatPanel, type PanelEvents } from "../../../widget/src/widget/ChatPanel";
import { Color, Palette } from "../../../widget/src/widget/Palette";
import type { BotLook as WidgetLook, FrameLayout, ScbConfig } from "../../../widget/src/widget/types";
import type { BotLook } from "../api/types";

export type PreviewState = "launcher" | "teaser" | "open";
export type PreviewScheme = "auto" | "light" | "dark";
export type PreviewDevice = "desktop" | "mobile";
export type PreviewChat = "empty" | "sample";

/** How the preview is shown. The editor owns it so focusing a field can switch it. */
export interface PreviewView {
  state: PreviewState;
  scheme: PreviewScheme;
  device: PreviewDevice;
  chat: PreviewChat;
}

/** What the preview shows: the draft look plus the few bits that live outside it. */
export interface PreviewContent {
  look: BotLook;
  greeting: string;
  logoUrl: string | null;
  bubbleIconUrl: string | null;
  cta: { label: string; url: string } | null;
  maxMessageChars: number;
}

interface Scene {
  content: PreviewContent;
  view: PreviewView;
}

// A phone-sized host page; the open chat fills it, as it does on a real phone.
const PHONE = { width: 360, height: 640 };
// Room left around the desktop frame so the preview reads as the corner of a page.
const DESKTOP_MIN_WIDTH = 440;
const PAGE_PAD = 24;
const PREVIEW_REPLY = "This is a preview, so nothing is sent. On your site the bot answers here.";

const SAMPLE_PICTURE = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 240"><rect width="400" height="240" fill="#e8edf3"/><rect x="40" y="50" width="320" height="140" rx="14" fill="#25313f"/><g fill="#93a1b0"><rect x="70" y="86" width="44" height="34" rx="5"/><rect x="128" y="86" width="44" height="34" rx="5"/><rect x="186" y="86" width="44" height="34" rx="5"/></g><g fill="#4fb6c4"><rect x="270" y="84" width="58" height="22" rx="4"/><rect x="270" y="122" width="58" height="22" rx="4"/></g><circle cx="80" cy="160" r="7" fill="#5cc98a"/><circle cx="104" cy="160" r="7" fill="#f0b84a"/></svg>`;

/** Bridges the dashboard's look model to the widget's own types and colour maths. */
export class WidgetBridge {
  private static pictureUrl: string | null | undefined;

  /** The theme the widget should use: the bot's own unless it is "auto", then the preview's choice. */
  static theme(look: BotLook, scheme: PreviewScheme): "light" | "dark" | "auto" {
    return look.theme !== "auto" ? look.theme : scheme;
  }

  /** The look as the embed page hands it to the widget (see the look contract, section 6). */
  static widgetLook(content: PreviewContent, view: PreviewView): WidgetLook {
    const { look } = content;
    const colors: NonNullable<WidgetLook["colors"]> = { accent: look.colors.accent, background: look.colors.background, text: look.colors.text };
    if (look.colors.user_bubble) colors.user_bubble = look.colors.user_bubble;
    if (look.colors.bot_bubble) colors.bot_bubble = look.colors.bot_bubble;
    if (look.colors.header_background) colors.header_background = look.colors.header_background;
    return {
      title: look.title,
      logo_url: content.logoUrl,
      bubble_icon_url: content.bubbleIconUrl,
      bubble_position: look.bubble_position === "bottom-left" ? "left" : "right",
      colors,
      placeholder: look.placeholder,
      theme: WidgetBridge.theme(look, view.scheme),
      typography: { ...look.typography },
      shape: { ...look.shape },
      panel: { ...look.panel },
      header: { ...look.header },
      launcher: { ...look.launcher },
      starter_questions: [...look.starter_questions],
    };
  }

  static config(content: PreviewContent, view: PreviewView): ScbConfig {
    return {
      bot_id: "preview",
      ticket: "",
      allowed_origins: [],
      turnstile_site_key: "",
      look: WidgetBridge.widgetLook(content, view),
      messages: { greeting: content.greeting, privacy_notice: content.look.privacy_notice },
      max_message_chars: Number.isInteger(content.maxMessageChars) && content.maxMessageChars > 0 ? content.maxMessageChars : 500,
    };
  }

  /**
   * The colours the widget would use for the three optional colours while they are left
   * unset, worked out by the widget's own Palette for the light or dark scheme.
   */
  static derivedColors(look: BotLook, scheme: "light" | "dark"): { user_bubble: string; bot_bubble: string; header_background: string } {
    const tokens = new Palette(
      { accent: Color.parse(look.colors.accent), background: Color.parse(look.colors.background), text: Color.parse(look.colors.text) },
      scheme,
    ).tokens();
    return { user_bubble: tokens["--scb-user"] ?? "", bot_bubble: tokens["--scb-bot"] ?? "", header_background: tokens["--scb-tint"] ?? "" };
  }

  /** A same-origin picture for the sample image card (the widget only shows images from its own origin). */
  static samplePicture(): string | null {
    if (WidgetBridge.pictureUrl === undefined) {
      try {
        WidgetBridge.pictureUrl = URL.createObjectURL(new Blob([SAMPLE_PICTURE], { type: "image/svg+xml" }));
      } catch {
        WidgetBridge.pictureUrl = null;
      }
    }
    return WidgetBridge.pictureUrl;
  }

  /**
   * The srcdoc the preview frame starts from: an empty page carrying the widget's stylesheet.
   * Entry animations are off, since the preview redraws on every keystroke and would replay them.
   */
  static srcdoc(): string {
    const still = ".scb-root *, .scb-root *::before { animation: none !important; }";
    return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>${widgetCss}</style><style>${still}</style></head><body></body></html>`;
  }
}

/**
 * Mounts the widget in a frame placed on a mock host page, the way the loader places it on a
 * real one. Every show() builds a fresh ChatPanel from the scene, then scripts it into the
 * requested state without moving focus out of the editor.
 */
export class WidgetStage {
  private panel: ChatPanel | null = null;
  private layout: FrameLayout | null = null;
  private scene: Scene | null = null;
  private ready = false;
  private scripting = false;
  private available = Number.POSITIVE_INFINITY;

  constructor(
    private readonly box: HTMLElement,
    private readonly page: HTMLElement,
    private readonly frame: HTMLIFrameElement,
    private readonly onStateChange: (state: PreviewState) => void,
  ) {
    frame.addEventListener("load", this.onLoad);
    frame.srcdoc = WidgetBridge.srcdoc();
  }

  private readonly onLoad = (): void => {
    this.ready = true;
    this.mount();
  };

  /** Shows a scene; before the frame has loaded, the latest scene waits for it. */
  show(content: PreviewContent, view: PreviewView): void {
    this.scene = { content, view };
    if (this.ready) this.mount();
  }

  /** Scales the mock page down to the width the sidebar gives it. */
  fit(width: number): void {
    this.available = width > 0 ? width : Number.POSITIVE_INFINITY;
    this.place();
  }

  /** True when the widget would show a teaser card (text set); the delay only matters on a real page. */
  static hasTeaser(look: BotLook): boolean {
    return look.launcher.teaser.trim() !== "";
  }

  private events(): PanelEvents {
    const report = (state: PreviewState) => {
      if (!this.scripting && this.scene?.view.state !== state) this.onStateChange(state);
    };
    return {
      onSend: (text) => {
        this.panel?.addMessage("user", text);
        this.panel?.clearInput();
        this.panel?.addMessage("bot", PREVIEW_REPLY);
      },
      onOpen: () => report("open"),
      onClose: () => report("launcher"),
      onTeaserDismiss: () => report("launcher"),
      onLayout: (layout) => {
        this.layout = layout;
        this.place();
      },
    };
  }

  private mount(): void {
    const doc = this.frame.contentDocument;
    if (!doc?.body || !this.scene) return;
    this.panel?.destroy();
    this.panel = null;
    const { content, view } = this.scene;
    const host = doc.createElement("div");
    doc.body.replaceChildren(host);
    this.scripting = true;
    try {
      // The dashboard's document is passed in so the widget treats the dashboard's own origin as
      // its page: uploaded logos (served by the admin API) and the sample picture pass its
      // same-origin image check. The nodes it builds are adopted into the frame on insertion.
      const panel = new ChatPanel(host, WidgetBridge.config(content, view), "bubble", this.events(), document);
      this.panel = panel;
      this.script(panel, content, view);
    } finally {
      this.scripting = false;
    }
    this.place();
  }

  private script(panel: ChatPanel, content: PreviewContent, view: PreviewView): void {
    if (content.greeting.trim()) panel.addMessage("bot", content.greeting);
    if (view.chat === "sample") this.sampleConversation(panel, content);
    if (view.state === "open") {
      // open() focuses the message box; a blocked panel skips that, so the editor keeps focus.
      panel.setBlocked(true);
      panel.open();
      panel.setBlocked(false);
    }
    if (view.chat === "empty") panel.offerStarters();
    if (view.state === "teaser" && WidgetStage.hasTeaser(content.look)) WidgetStage.revealTeaser(panel);
    // On a phone the widget switches to its full-screen layout by screen width, which this
    // screen does not have, so the phone preview sets the same marker itself.
    if (view.device === "mobile") this.frame.contentDocument?.querySelector(".scb-root")?.setAttribute("data-compact", "");
  }

  private sampleConversation(panel: ChatPanel, content: PreviewContent): void {
    const picture = WidgetBridge.samplePicture();
    panel.addMessage("user", "Which ports does the gateway have?");
    panel.addMessage(
      "bot",
      "Four Ethernet ports on the left and two isolated serial ports on the right. Here is the front panel.",
      picture ? [{ url: picture, caption: "Front panel and port layout" }] : [],
    );
    panel.addMessage("user", "Can someone help me size one?");
    const cta = content.cta;
    const offer = cta && cta.url.startsWith("https://") ? `Of course. ${cta.label}: ${cta.url}` : "Of course. Our team will be happy to help you size it.";
    panel.addMessage("bot", offer);
  }

  // The widget shows its teaser after the bot's delay; the preview shows it at once. showTeaser
  // is internal to ChatPanel, so fall back to the public, delayed path if it ever goes away.
  private static revealTeaser(panel: ChatPanel): void {
    const reveal = (panel as unknown as { showTeaser?: () => void }).showTeaser;
    if (typeof reveal === "function") reveal.call(panel);
    else panel.scheduleTeaser();
  }

  /** Sizes the mock page and puts the frame where the loader would. */
  private place(): void {
    const layout = this.layout;
    const scene = this.scene;
    if (!layout || !scene) return;
    const mobile = scene.view.device === "mobile";
    const open = this.panel?.isOpen() ?? scene.view.state === "open";
    const page = mobile
      ? PHONE
      : { width: Math.max(DESKTOP_MIN_WIDTH, layout.open_width + layout.margin_x + PAGE_PAD * 2), height: layout.open_height + layout.margin_y + PAGE_PAD };
    const frame = this.frame.style;
    if (mobile && open) {
      Object.assign(frame, { width: "100%", height: "100%", left: "0", right: "auto", bottom: "0" });
    } else {
      Object.assign(frame, {
        width: `${open ? layout.open_width : layout.closed_width}px`,
        height: `${open ? layout.open_height : layout.closed_height}px`,
        bottom: `${layout.margin_y}px`,
        left: layout.side === "left" ? `${layout.margin_x}px` : "auto",
        right: layout.side === "left" ? "auto" : `${layout.margin_x}px`,
      });
    }
    const scale = Math.min(1, this.available / page.width);
    this.page.style.width = `${page.width}px`;
    this.page.style.height = `${page.height}px`;
    this.page.style.transform = scale < 1 ? `scale(${scale})` : "";
    this.page.dataset.scheme = WidgetBridge.theme(scene.content.look, scene.view.scheme);
    this.page.dataset.device = scene.view.device;
    this.box.style.height = `${Math.ceil(page.height * scale)}px`;
  }

  destroy(): void {
    this.frame.removeEventListener("load", this.onLoad);
    this.panel?.destroy();
    this.panel = null;
    this.ready = false;
  }
}
