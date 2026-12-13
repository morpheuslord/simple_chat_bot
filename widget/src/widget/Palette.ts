// Colour maths for the widget's look: parsing, WCAG contrast and mixing.
// Everything the visitor reads is checked against the surface it sits on,
// whatever colours the bot owner picked.

export type Scheme = "light" | "dark";

// WCAG AA for normal text, and the 3:1 floor for focus rings and icons.
export const AA_TEXT = 4.5;
export const AA_UI = 3;

const HEX = /^#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i;
const FUNC = /^(rgb|hsl)a?\(\s*([^)]*)\)$/i;

export class Color {
  private constructor(
    readonly r: number,
    readonly g: number,
    readonly b: number,
  ) {}

  static rgb(r: number, g: number, b: number): Color {
    const c = (v: number): number => Math.round(Math.min(255, Math.max(0, Number.isFinite(v) ? v : 0)));
    return new Color(c(r), c(g), c(b));
  }

  // Reads #hex, rgb()/rgba() and hsl()/hsla(), comma or space separated.
  // Alpha is ignored: the widget always paints colours fully opaque.
  static parse(value: string | null | undefined): Color | null {
    if (typeof value !== "string") return null;
    const text = value.trim();
    const hex = HEX.exec(text)?.[1];
    if (hex) {
      const full = hex.length <= 4 ? Array.from(hex, (ch) => ch + ch).join("") : hex;
      const n = (i: number): number => Number.parseInt(full.slice(i, i + 2), 16);
      return Color.rgb(n(0), n(2), n(4));
    }
    const fn = FUNC.exec(text);
    if (!fn) return null;
    const parts = (fn[2] ?? "").split(/[\s,/]+/).filter(Boolean).slice(0, 3);
    if (parts.length < 3 || parts.some((p) => !/^\d*\.?\d+%?$/.test(p))) return null;
    const num = (p: string, scale: number): number => (p.endsWith("%") ? (parseFloat(p) / 100) * scale : parseFloat(p));
    const [a = "", b = "", c = ""] = parts;
    if ((fn[1] ?? "").toLowerCase() === "rgb") return Color.rgb(num(a, 255), num(b, 255), num(c, 255));
    return Color.hsl(parseFloat(a), num(b, 1), num(c, 1));
  }

  private static hsl(h: number, s: number, l: number): Color {
    const sat = Math.min(1, Math.max(0, s));
    const lig = Math.min(1, Math.max(0, l));
    const k = (n: number): number => (n + (((h % 360) + 360) % 360) / 30) % 12;
    const a = sat * Math.min(lig, 1 - lig);
    const f = (n: number): number => 255 * (lig - a * Math.max(-1, Math.min(k(n) - 3, 9 - k(n), 1)));
    return Color.rgb(f(0), f(8), f(4));
  }

  // WCAG 2 relative luminance, 0 (black) to 1 (white).
  get luminance(): number {
    const lin = (v: number): number => {
      const s = v / 255;
      return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    };
    return 0.2126 * lin(this.r) + 0.7152 * lin(this.g) + 0.0722 * lin(this.b);
  }

  contrast(other: Color): number {
    const [hi, lo] = [this.luminance, other.luminance].sort((x, y) => y - x) as [number, number];
    return (hi + 0.05) / (lo + 0.05);
  }

  // Moves this colour toward another; weight 0 keeps it, 1 becomes the other.
  mix(other: Color, weight: number): Color {
    const w = Math.min(1, Math.max(0, weight));
    return Color.rgb(this.r + (other.r - this.r) * w, this.g + (other.g - this.g) * w, this.b + (other.b - this.b) * w);
  }

  get hex(): string {
    return `#${[this.r, this.g, this.b].map((v) => v.toString(16).padStart(2, "0")).join("")}`;
  }
}

const WHITE = Color.rgb(255, 255, 255);
const BLACK = Color.rgb(0, 0, 0);

// Tuned defaults for each scheme, used when the bot's own colours do not fit it.
// The light scheme is the Margin palette: ink #1C2030 on white, warn text
// #5C4A00 on the soft marker yellow.
const DEFAULTS: Record<Scheme, { surface: Color; text: Color; warn: Color }> = {
  light: { surface: WHITE, text: Color.rgb(28, 32, 48), warn: Color.rgb(92, 74, 0) },
  dark: { surface: Color.rgb(22, 24, 30), text: Color.rgb(233, 236, 241), warn: Color.rgb(246, 178, 72) },
};
// Margin ultramarine.
const DEFAULT_ACCENT = Color.rgb(51, 65, 214);
// Margin's sunken grey: the bot bubble on a plain white panel.
const SUNKEN = Color.rgb(243, 244, 248);
// Margin's warning background, a soft wash of the marker yellow.
const WARN_SOFT = Color.rgb(255, 248, 219);
// Margin's marker yellow: the footnote dot of the mark on the accent launcher.
const MARKER = Color.rgb(255, 226, 122);

export interface LookColors {
  accent?: Color | null;
  background?: Color | null;
  text?: Color | null;
  // Optional overrides; derived from the three above when missing.
  userBubble?: Color | null;
  botBubble?: Color | null;
  headerBackground?: Color | null;
}

// The header's two gradient stops and the text drawn over them.
interface HeaderShades {
  top: Color;
  bottom: Color;
  text: Color;
  muted: Color;
  // The mark's footnote dot: the accent, kept at 3:1 against both stops.
  mark: Color;
}

// Turns the bot's accent/background/text into the full set of CSS custom
// properties for one scheme. Every text colour is checked for 4.5:1 against
// the surface it is drawn on; the owner's colours are kept when they pass.
export class Palette {
  constructor(
    private readonly colors: LookColors,
    readonly scheme: Scheme,
  ) {}

  // The readable ink for a background: the tuned light or dark text,
  // falling back to pure black or white, which always reach 4.5:1.
  static readableOn(bg: Color): Color {
    const tuned = [DEFAULTS.light.text, DEFAULTS.dark.text, WHITE]
      .filter((c) => c.contrast(bg) >= AA_TEXT)
      .sort((x, y) => y.contrast(bg) - x.contrast(bg));
    return tuned[0] ?? (BLACK.contrast(bg) >= WHITE.contrast(bg) ? BLACK : WHITE);
  }

  // Nudges a colour toward the readable ink until it reaches the ratio.
  static ensure(fg: Color, bg: Color, ratio: number = AA_TEXT): Color {
    if (fg.contrast(bg) >= ratio) return fg;
    const ink = Palette.readableOn(bg);
    for (let w = 0.1; w < 1; w += 0.1) {
      const step = fg.mix(ink, w);
      if (step.contrast(bg) >= ratio) return step;
    }
    return ink;
  }

  // A background only counts for a scheme when it clearly belongs to it,
  // so a white brand background never lands in dark mode and vice versa.
  private fits(c: Color): boolean {
    return this.scheme === "dark" ? c.luminance < 0.08 : c.luminance > 0.4;
  }

  tokens(): Record<string, string> {
    const dark = this.scheme === "dark";
    const base = DEFAULTS[this.scheme];
    const accent = this.colors.accent ?? DEFAULT_ACCENT;
    const picked = this.colors.background;
    const surface = picked && this.fits(picked) ? picked : dark ? base.surface.mix(accent, 0.05) : base.surface;
    const owned = this.colors.text;
    const text = Palette.ensure(owned && owned.contrast(surface) >= AA_TEXT ? owned : base.text, surface);
    const bot = this.colors.botBubble ?? this.botBubble(surface, text);
    // Margin: the visitor's own words sit in ink, the bot's on a sunken grey.
    // In the dark scheme the ink is light, so the accent carries them instead.
    const user = this.colors.userBubble ?? (dark ? accent : text);
    const field = dark ? surface.mix(WHITE, 0.045) : surface;
    const muted = Palette.ensure(text.mix(surface, 0.4), surface);
    const head = this.header(surface, accent, text, muted);
    const onAccent = Palette.readableOn(accent);
    const warnBg = !dark && surface.hex === WHITE.hex ? WARN_SOFT : surface.mix(base.warn, dark ? 0.14 : 0.08);
    return {
      "--scb-accent": accent.hex,
      "--scb-on-accent": onAccent.hex,
      "--scb-bg": surface.hex,
      "--scb-text": text.hex,
      "--scb-muted": muted.hex,
      "--scb-line": surface.mix(text, dark ? 0.16 : 0.12).hex,
      "--scb-bot": bot.hex,
      "--scb-bot-text": Palette.ensure(text, bot).hex,
      "--scb-link": Palette.ensure(accent, bot).hex,
      "--scb-link-surface": Palette.ensure(accent, surface).hex,
      "--scb-user": user.hex,
      "--scb-user-text": Palette.readableOn(user).hex,
      "--scb-focus": Palette.ensure(accent, surface, AA_UI).hex,
      "--scb-tint": head.top.hex,
      "--scb-tint-soft": head.bottom.hex,
      "--scb-head-text": head.text.hex,
      "--scb-head-muted": head.muted.hex,
      "--scb-head-mark": head.mark.hex,
      // The mark on the launcher: a bubble in the on-accent ink, its dot in
      // the marker yellow while that stays apart from the accent.
      "--scb-launcher-dot": (MARKER.contrast(accent) >= AA_UI ? MARKER : onAccent).hex,
      "--scb-field": field.hex,
      "--scb-placeholder": Palette.ensure(muted, field).hex,
      "--scb-warn": Palette.ensure(base.warn, warnBg).hex,
      "--scb-warn-bg": warnBg.hex,
    };
  }

  // A plain white panel gets Margin's sunken grey; any other surface a faint
  // wash of its own text colour, so the bubble always belongs to the panel.
  private botBubble(surface: Color, text: Color): Color {
    if (this.scheme === "dark") return surface.mix(text, 0.09);
    return surface.hex === WHITE.hex ? SUNKEN : surface.mix(text, 0.055);
  }

  // Without an owner's header colour the header is a light wash of the accent.
  // With one, the second gradient stop moves away from the text colour, so
  // text that reads on the first stop reads on the whole gradient too.
  private header(surface: Color, accent: Color, text: Color, muted: Color): HeaderShades {
    const dark = this.scheme === "dark";
    const custom = this.colors.headerBackground;
    if (!custom) {
      const tint = surface.mix(accent, dark ? 0.16 : 0.085);
      const bottom = surface.mix(accent, dark ? 0.05 : 0.025);
      const ink = Palette.ensure(text, tint);
      return {
        top: tint,
        bottom,
        text: ink,
        muted: Palette.ensure(muted, tint),
        mark: Palette.markOn(accent, tint, bottom, ink),
      };
    }
    const ink = Palette.ensure(text, custom);
    const bottom = custom.mix(ink.luminance > custom.luminance ? BLACK : WHITE, 0.12);
    const soft = Palette.ensure(ink.mix(custom, 0.3), custom);
    const fits = soft.contrast(custom) >= AA_TEXT && soft.contrast(bottom) >= AA_TEXT;
    return { top: custom, bottom, text: ink, muted: fits ? soft : ink, mark: Palette.markOn(accent, custom, bottom, ink) };
  }

  // The accent nudged to 3:1 on the first header stop; if that misses the
  // second stop, the header's own ink, which reads on both.
  private static markOn(accent: Color, top: Color, bottom: Color, ink: Color): Color {
    const mark = Palette.ensure(accent, top, AA_UI);
    return mark.contrast(bottom) >= AA_UI ? mark : ink;
  }
}
