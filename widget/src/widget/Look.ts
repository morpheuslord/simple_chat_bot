import type { BotLook, FontPreset, FrameLayout, LauncherIcon } from "./types";

type Side = "left" | "right";
type Shadow = "none" | "soft" | "strong";

// Room left around the panel and launcher inside the frame so their shadows
// are not cut off. A strong shadow needs more.
const ROOM: Record<Shadow, number> = { none: 12, soft: 12, strong: 20 };
// Space between the launcher and the panel or teaser above it.
const GAP = 12;
const TEASER_WIDTH = 260;
const TEASER_LINES = 3;
// A labelled pill never grows past this; its label is cut with an ellipsis.
const PILL_MAX = 240;

// The non-colour half of the bot's look, checked and filled in with defaults.
// The server always sends every field, so these only apply to a look that is
// missing or junk; they follow the Margin design (16px panel and bubbles, a
// plain header on the panel's own surface). Colours go through Palette.
export class Look {
  readonly side: Side;
  readonly font: FontPreset;
  readonly fontSize: number;
  readonly panelRadius: number;
  readonly bubbleRadius: number;
  readonly messageStyle: "bubbles" | "flat";
  readonly density: "compact" | "comfortable";
  readonly shadow: Shadow;
  readonly panelWidth: number;
  readonly panelHeight: number;
  readonly offsetX: number;
  readonly offsetY: number;
  readonly headerStyle: "solid" | "gradient" | "minimal";
  readonly subtitle: string;
  readonly showAvatar: boolean;
  readonly launcherShape: "circle" | "rounded-square" | "pill";
  readonly launcherSize: number;
  readonly label: string;
  readonly icon: LauncherIcon;
  readonly teaser: string;
  readonly teaserDelayMs: number;
  readonly starters: readonly string[];

  constructor(raw: BotLook | null | undefined) {
    const look: BotLook = Look.section(raw);
    const type = Look.section(look.typography);
    const shape = Look.section(look.shape);
    const panel = Look.section(look.panel);
    const header = Look.section(look.header);
    const launcher = Look.section(look.launcher);

    this.side = look.bubble_position === "left" ? "left" : "right";
    this.font = Look.pick(type.font, ["system", "humanist", "geometric", "serif", "mono", "rounded"], "system");
    this.fontSize = Look.int(type.size, 13, 17, 15);
    this.panelRadius = Look.int(shape.panel_radius, 0, 28, 16);
    this.bubbleRadius = Look.int(shape.bubble_radius, 0, 28, 16);
    this.messageStyle = Look.pick(shape.message_style, ["bubbles", "flat"], "bubbles");
    this.density = Look.pick(shape.density, ["compact", "comfortable"], "comfortable");
    this.shadow = Look.pick(shape.shadow, ["none", "soft", "strong"], "soft");
    this.panelWidth = Look.int(panel.width, 320, 480, 380);
    this.panelHeight = Look.int(panel.height, 420, 720, 588);
    this.offsetX = Look.int(panel.offset_x, 8, 64, 24);
    this.offsetY = Look.int(panel.offset_y, 8, 64, 24);
    this.headerStyle = Look.pick(header.style, ["solid", "gradient", "minimal"], "minimal");
    this.subtitle = Look.text(header.subtitle, 80, "Usually replies instantly");
    this.showAvatar = header.show_avatar !== false;
    this.launcherShape = Look.pick(launcher.shape, ["circle", "rounded-square", "pill"], "circle");
    this.launcherSize = Look.int(launcher.size, 44, 72, 56);
    this.label = Look.text(launcher.label, 24, "");
    this.icon = Look.pick(launcher.icon, ["chat", "sparkle", "help", "headset"], "chat");
    this.teaser = Look.text(launcher.teaser, 140, "");
    this.teaserDelayMs = Look.int(launcher.teaser_delay_s, 0, 120, 0) * 1000;
    const starters = Array.isArray(look.starter_questions) ? look.starter_questions : [];
    this.starters = starters
      .map((q) => Look.text(q, 80, ""))
      .filter(Boolean)
      .slice(0, 4);
  }

  // Treats anything that is not a plain object as missing.
  private static section<T extends object>(value: T | null | undefined): Partial<T> {
    return typeof value === "object" && value !== null && !Array.isArray(value) ? value : {};
  }

  private static pick<T extends string>(value: unknown, allowed: readonly T[], fallback: T): T {
    return allowed.includes(value as T) ? (value as T) : fallback;
  }

  // Whole numbers only; out-of-range values are pulled back into range.
  private static int(value: unknown, min: number, max: number, fallback: number): number {
    return typeof value === "number" && Number.isInteger(value) ? Math.min(max, Math.max(min, value)) : fallback;
  }

  private static text(value: unknown, max: number, fallback: string): string {
    return typeof value === "string" ? Array.from(value.trim()).slice(0, max).join("") : fallback;
  }

  get labelled(): boolean {
    return this.launcherShape === "pill" && this.label !== "";
  }

  get hasTeaser(): boolean {
    return this.teaser !== "" && this.teaserDelayMs > 0;
  }

  private get room(): number {
    return ROOM[this.shadow];
  }

  // How far inside the frame the launcher sits. The rest of the offset is the
  // frame's own distance from the viewport edge.
  private get edgeX(): number {
    return Math.min(this.room, this.offsetX);
  }

  private get edgeY(): number {
    return Math.min(this.room, this.offsetY);
  }

  // Three lines of teaser text plus its padding.
  private get teaserMax(): number {
    return Math.ceil((this.fontSize - 1) * 1.45 * TEASER_LINES) + 20;
  }

  // Data attributes the stylesheet keys its variants on.
  attributes(): Record<string, string> {
    return {
      side: this.side,
      font: this.font,
      density: this.density,
      shadow: this.shadow,
      messages: this.messageStyle,
      header: this.headerStyle,
      launcher: this.launcherShape,
    };
  }

  // Sizes as CSS custom properties. Every value is a whole number of pixels.
  vars(): Record<string, string> {
    const px = (n: number): string => `${n}px`;
    return {
      "--scb-font-size": px(this.fontSize),
      "--scb-panel-radius": px(this.panelRadius),
      "--scb-bubble-radius": px(this.bubbleRadius),
      "--scb-launcher-size": px(this.launcherSize),
      "--scb-edge-x": px(this.edgeX),
      "--scb-edge-y": px(this.edgeY),
      "--scb-room": px(this.room),
      "--scb-teaser-width": px(TEASER_WIDTH),
      "--scb-teaser-max": px(this.teaserMax),
    };
  }

  // The frame the host page should give the bubble iframe. `launcherWidth` is
  // the launcher's rendered width, or 0 before layout, when the widest a
  // labelled pill can get is assumed so nothing is ever clipped.
  frame(launcherWidth: number, teaser: boolean): FrameLayout {
    const assumed = this.labelled ? PILL_MAX : this.launcherSize;
    const launcher = Math.min(PILL_MAX, Math.max(this.launcherSize, Math.ceil(launcherWidth) || assumed));
    const closedWidth = teaser ? Math.max(launcher, TEASER_WIDTH) : launcher;
    const above = teaser ? GAP + this.teaserMax : 0;
    return {
      side: this.side,
      margin_x: this.offsetX - this.edgeX,
      margin_y: this.offsetY - this.edgeY,
      closed_width: this.edgeX + closedWidth + this.room,
      closed_height: this.edgeY + this.launcherSize + above + this.room,
      open_width: this.edgeX + this.panelWidth + this.room,
      open_height: this.edgeY + this.launcherSize + GAP + this.panelHeight + this.room,
    };
  }
}
