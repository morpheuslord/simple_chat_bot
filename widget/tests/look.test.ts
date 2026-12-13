import { describe, expect, it } from "vitest";
import widgetCss from "../src/widget/widget.css?raw";
import { Look } from "../src/widget/Look";
import { Color, Palette } from "../src/widget/Palette";
import type { BotLook } from "../src/widget/types";

// The frame the loader used before looks could change it.
const ORIGINAL_FRAME = {
  side: "right",
  margin_x: 12,
  margin_y: 12,
  closed_width: 80,
  closed_height: 80,
  open_width: 404,
  open_height: 680,
};

describe("Look defaults", () => {
  it.each([
    ["missing", undefined],
    ["null", null],
    ["empty", {}],
    ["junk sections", { typography: "big", shape: 7, panel: [], header: null, launcher: true, starter_questions: "x" }],
  ])("a %s look gets the Margin defaults and the original frame", (_name, raw) => {
    const look = new Look(raw as BotLook);
    expect(look.frame(56, false)).toEqual(ORIGINAL_FRAME);
    expect(look.attributes()).toEqual({
      side: "right",
      font: "system",
      density: "comfortable",
      shadow: "soft",
      messages: "bubbles",
      header: "minimal",
      launcher: "circle",
    });
    expect(look.vars()).toMatchObject({ "--scb-panel-radius": "16px", "--scb-bubble-radius": "16px" });
    expect(look.subtitle).toBe("Usually replies instantly");
    expect(look.showAvatar).toBe(true);
    expect(look.icon).toBe("chat");
    expect(look.labelled).toBe(false);
    expect(look.hasTeaser).toBe(false);
    expect(look.starters).toEqual([]);
  });

  it("the stylesheet's fallback values match Look's defaults", () => {
    expect(widgetCss.length).toBeGreaterThan(1000);
    const root = /\.scb-root \{([^}]*)\}/.exec(widgetCss)?.[1] ?? "";
    for (const [name, value] of Object.entries(new Look({}).vars())) {
      expect(root, name).toContain(`${name}: ${value};`);
    }
  });

  it("the stylesheet's fallback colours are the Margin palette Palette derives", () => {
    const root = /\.scb-root \{([^}]*)\}/.exec(widgetCss)?.[1] ?? "";
    const declared = new Map(Array.from(root.matchAll(/(--scb-[a-z-]+):\s*(#[0-9a-f]{3,6});/gi), (m) => [m[1]!, m[2]!]));
    const tokens = new Palette({}, "light").tokens();
    for (const name of ["--scb-accent", "--scb-on-accent", "--scb-bg", "--scb-text", "--scb-bot", "--scb-user", "--scb-user-text", "--scb-focus", "--scb-head-mark", "--scb-launcher-dot"]) {
      expect(declared.has(name), name).toBe(true);
      expect(Color.parse(declared.get(name))?.hex, name).toBe(tokens[name]);
    }
    expect(Color.parse(declared.get("--scb-accent"))?.hex).toBe("#3341d6");
    expect(Color.parse(declared.get("--scb-user"))?.hex).toBe("#1c2030");
    expect(Color.parse(declared.get("--scb-bot"))?.hex).toBe("#f3f4f8");
  });

  it("the stylesheet keeps the Margin shape, a system font and quiet motion", () => {
    // 16px bubbles with a 4px corner on the speaker's side.
    expect(widgetCss).toMatch(/\.scb-bot \.scb-bubble \{[^}]*border-bottom-left-radius: min\(4px, var\(--scb-bubble-radius\)\)/);
    expect(widgetCss).toMatch(/\.scb-user \.scb-bubble \{[^}]*border-bottom-right-radius: min\(4px, var\(--scb-bubble-radius\)\)/);
    // Hairline panel border.
    expect(widgetCss).toMatch(/\.scb-panel \{[^}]*border: 1px solid var\(--scb-line\)/);
    // No web font is fetched: the default stack is the system's own.
    expect(widgetCss).toMatch(/--scb-font: ui-sans-serif, system-ui/);
    expect(widgetCss).not.toMatch(/@font-face|@import|url\(/);
    // Reduced motion turns animations and transitions off.
    expect(widgetCss).toMatch(/@media \(prefers-reduced-motion: reduce\) \{[^@]*animation: none !important;[^@]*transition: none !important;/);
    // No gradients in the default look: the minimal header paints a flat surface.
    expect(widgetCss).toMatch(/\.scb-root\[data-header="minimal"\] \.scb-header \{[^}]*background: var\(--scb-bg\)/);
  });

  it("nothing in the stylesheet is wider than a 320px phone", () => {
    // The diagram stage is off screen on purpose, where mermaid measures labels.
    const onScreen = widgetCss.replace(/\.scb-diagram-stage \{[^}]*\}/, "");
    for (const m of onScreen.matchAll(/(?:^|[^-])(?:min-)?width:\s*(\d+)px/g)) {
      expect(Number(m[1]), m[0]).toBeLessThanOrEqual(320);
    }
  });

  it("every size it emits is a whole number of pixels", () => {
    const looks: BotLook[] = [{}, { typography: { size: 17 }, shape: { shadow: "strong" }, launcher: { size: 72 } }];
    for (const raw of looks) {
      for (const value of Object.values(new Look(raw).vars())) expect(value).toMatch(/^\d+px$/);
    }
  });
});

describe("Look values", () => {
  it("keeps every valid option", () => {
    const look = new Look({
      bubble_position: "left",
      typography: { font: "mono", size: 13 },
      shape: { panel_radius: 0, bubble_radius: 28, message_style: "flat", density: "compact", shadow: "none" },
      panel: { width: 480, height: 720, offset_x: 64, offset_y: 8 },
      header: { style: "minimal", subtitle: "", show_avatar: false },
      launcher: { shape: "pill", size: 44, label: "Ask us", icon: "headset", teaser: "Hi!", teaser_delay_s: 3 },
      starter_questions: ["A?", "B?"],
    });
    expect(look.attributes()).toEqual({
      side: "left",
      font: "mono",
      density: "compact",
      shadow: "none",
      messages: "flat",
      header: "minimal",
      launcher: "pill",
    });
    expect(look.vars()).toMatchObject({
      "--scb-font-size": "13px",
      "--scb-panel-radius": "0px",
      "--scb-bubble-radius": "28px",
      "--scb-launcher-size": "44px",
    });
    expect(look.subtitle).toBe("");
    expect(look.showAvatar).toBe(false);
    expect(look.labelled).toBe(true);
    expect(look.hasTeaser).toBe(true);
    expect(look.teaserDelayMs).toBe(3000);
    expect(look.starters).toEqual(["A?", "B?"]);
  });

  it.each([
    ["too small", { typography: { size: 2 }, panel: { width: 1, offset_x: -100 }, launcher: { size: 0 } }, [13, 320, 8, 44]],
    ["too big", { typography: { size: 99 }, panel: { width: 1e9, offset_x: 1e9 }, launcher: { size: 1e6 } }, [17, 480, 64, 72]],
    ["not whole", { typography: { size: 14.5 }, panel: { width: 400.2, offset_x: 9.9 }, launcher: { size: 50.5 } }, [15, 380, 24, 56]],
    ["not numbers", { typography: { size: "16" }, panel: { width: NaN, offset_x: Infinity }, launcher: { size: null } }, [15, 380, 24, 56]],
  ])("pulls %s numbers back into range or to the default", (_name, raw, expected) => {
    const look = new Look(raw as BotLook);
    expect([look.fontSize, look.panelWidth, look.offsetX, look.launcherSize]).toEqual(expected);
  });

  it.each([
    ["typography", "font", ["Comic Sans", "SYSTEM", "url(x)", 1]],
    ["shape", "message_style", ["cards", "", null]],
    ["shape", "shadow", ["huge", "0 0 9px red", {}]],
    ["header", "style", ["neon", "GRADIENT"]],
    ["launcher", "shape", ["star", "square"]],
    ["launcher", "icon", ["<svg>", "skull"]],
  ])("ignores unknown %s.%s values", (section, field, values) => {
    const defaults = new Look({}).attributes();
    for (const value of values) {
      expect(new Look({ [section]: { [field]: value } } as BotLook).attributes()).toEqual(defaults);
    }
    expect(new Look({ launcher: { icon: "skull" } } as unknown as BotLook).icon).toBe("chat");
  });

  it("only treats false as hiding the avatar", () => {
    for (const value of ["false", 0, null, undefined]) {
      expect(new Look({ header: { show_avatar: value } } as unknown as BotLook).showAvatar).toBe(true);
    }
  });

  it("trims and caps texts, and keeps only real starter questions", () => {
    const look = new Look({
      header: { subtitle: `  ${"s".repeat(200)}  ` },
      launcher: { label: "x".repeat(50), teaser: "😀".repeat(200), teaser_delay_s: 5 },
      starter_questions: ["  one  ", "", "   ", 42, null, "two", "q".repeat(200), "four", "five"] as unknown as string[],
    });
    expect(look.subtitle).toBe("s".repeat(80));
    expect(look.label).toBe("x".repeat(24));
    // Cut by characters, never in the middle of an emoji.
    expect(Array.from(look.teaser)).toHaveLength(140);
    expect(look.teaser).toBe("😀".repeat(140));
    expect(look.starters).toEqual(["one", "two", "q".repeat(80), "four"]);
  });

  it("a label only counts on the pill, and a teaser needs both text and a delay", () => {
    expect(new Look({ launcher: { shape: "circle", label: "Ask" } }).labelled).toBe(false);
    expect(new Look({ launcher: { shape: "pill", label: "" } }).labelled).toBe(false);
    expect(new Look({ launcher: { teaser: "Hi", teaser_delay_s: 0 } }).hasTeaser).toBe(false);
    expect(new Look({ launcher: { teaser: "", teaser_delay_s: 5 } }).hasTeaser).toBe(false);
    expect(new Look({ launcher: { teaser: "   ", teaser_delay_s: 5 } }).hasTeaser).toBe(false);
  });
});

describe("Look frame", () => {
  it("follows the panel and launcher sizes", () => {
    const look = new Look({ panel: { width: 480, height: 720 }, launcher: { size: 72 } });
    expect(look.frame(72, false)).toMatchObject({
      closed_width: 12 + 72 + 12,
      closed_height: 12 + 72 + 12,
      open_width: 12 + 480 + 12,
      open_height: 12 + 72 + 12 + 720 + 12,
    });
  });

  it("splits the offset between the page margin and the room inside the frame", () => {
    expect(new Look({ panel: { offset_x: 64, offset_y: 40 } }).frame(56, false)).toMatchObject({ margin_x: 52, margin_y: 28 });
    // Below the shadow room the frame touches the viewport edge and the launcher keeps its offset.
    const tight = new Look({ panel: { offset_x: 8, offset_y: 8 } });
    expect(tight.frame(56, false)).toMatchObject({ margin_x: 0, margin_y: 0, closed_width: 8 + 56 + 12 });
    expect(tight.vars()).toMatchObject({ "--scb-edge-x": "8px", "--scb-edge-y": "8px" });
  });

  it("leaves more room for a strong shadow", () => {
    const look = new Look({ shape: { shadow: "strong" } });
    expect(look.frame(56, false)).toEqual({ ...ORIGINAL_FRAME, margin_x: 4, margin_y: 4, closed_width: 96, closed_height: 96, open_width: 420, open_height: 696 });
    expect(look.vars()["--scb-room"]).toBe("20px");
  });

  it("grows for a labelled pill, assuming the widest pill until it is measured", () => {
    const look = new Look({ launcher: { shape: "pill", label: "Chat with sales" } });
    expect(look.frame(0, false).closed_width).toBe(12 + 240 + 12);
    expect(look.frame(151.2, false).closed_width).toBe(12 + 152 + 12);
    // A measurement can never shrink the launcher or blow up the frame.
    expect(look.frame(10, false).closed_width).toBe(12 + 56 + 12);
    expect(look.frame(99999, false).closed_width).toBe(12 + 240 + 12);
  });

  it("makes room above the launcher for the teaser", () => {
    const look = new Look({ typography: { size: 17 }, launcher: { teaser: "Hi", teaser_delay_s: 2 } });
    const teaserMax = Math.ceil(16 * 1.45 * 3) + 20;
    expect(look.vars()["--scb-teaser-max"]).toBe(`${teaserMax}px`);
    expect(look.frame(56, true)).toMatchObject({
      closed_width: 12 + 260 + 12,
      closed_height: 12 + 56 + 12 + teaserMax + 12,
      open_width: 404,
      open_height: 680,
    });
  });
});
