import { describe, expect, it } from "vitest";
import { AA_TEXT, AA_UI, Color, Palette, type Scheme } from "../src/widget/Palette";

const hex = (v: string): Color => Color.parse(v)!;

// Pairs of [text token, background token] that must reach 4.5:1.
const TEXT_PAIRS: [string, string][] = [
  ["--scb-text", "--scb-bg"],
  ["--scb-muted", "--scb-bg"],
  ["--scb-bot-text", "--scb-bot"],
  ["--scb-link", "--scb-bot"],
  ["--scb-on-accent", "--scb-accent"],
  ["--scb-head-text", "--scb-tint"],
  ["--scb-head-muted", "--scb-tint"],
  ["--scb-placeholder", "--scb-field"],
  ["--scb-warn", "--scb-warn-bg"],
];

function checkReadable(tokens: Record<string, string>): void {
  for (const [fg, bg] of TEXT_PAIRS) {
    const ratio = hex(tokens[fg]!).contrast(hex(tokens[bg]!));
    expect(ratio, `${fg} on ${bg}: ${tokens[fg]} / ${tokens[bg]}`).toBeGreaterThanOrEqual(AA_TEXT);
  }
  expect(hex(tokens["--scb-focus"]!).contrast(hex(tokens["--scb-bg"]!))).toBeGreaterThanOrEqual(AA_UI);
}

// A small deterministic generator so the sweep is the same on every run.
function* colours(count: number): Generator<Color> {
  let seed = 7;
  for (let i = 0; i < count; i += 1) {
    seed = (seed * 1103515245 + 12345) % 2 ** 31;
    yield Color.rgb(seed & 255, (seed >> 8) & 255, (seed >> 16) & 255);
  }
}

describe("Color.parse", () => {
  it.each([
    ["#fff", "#ffffff"],
    ["#FFF", "#ffffff"],
    ["#0f08", "#00ff00"],
    ["#123456", "#123456"],
    ["#12345678", "#123456"],
    ["  #abcdef  ", "#abcdef"],
    ["rgb(1, 2, 3)", "#010203"],
    ["rgb(1 2 3)", "#010203"],
    ["rgba(255, 0, 0, 0.5)", "#ff0000"],
    ["rgb(100% 50% 0% / 20%)", "#ff8000"],
    ["rgb(999, 0, 0)", "#ff0000"],
    ["hsl(0, 100%, 50%)", "#ff0000"],
    ["hsl(120 100% 25%)", "#008000"],
    ["hsl(480 100% 25%)", "#008000"],
    ["hsla(240, 100%, 50%, .3)", "#0000ff"],
    ["hsl(0 0% 100%)", "#ffffff"],
  ])("reads %j", (input, expected) => {
    expect(Color.parse(input)?.hex).toBe(expected);
  });

  it.each([
    "",
    "#",
    "#12",
    "#12345",
    "#1234567",
    "#ggg",
    "red",
    "rgb(1, 2)",
    "rgb(-1, 2, 3)",
    "rgb(1e3, 2, 3)",
    "rgb(a, b, c)",
    "rgb(1, 2, 3",
    "url(x)",
    "expression(alert(1))",
    "rgb(1,2,3); background: red",
  ])("rejects %j", (input) => {
    expect(Color.parse(input)).toBeNull();
  });

  it("rejects values that are not strings", () => {
    for (const value of [null, undefined, 42, {}, []]) expect(Color.parse(value as unknown as string)).toBeNull();
  });

  it("clamps and rounds channels", () => {
    expect(Color.rgb(-20, 300, Number.NaN).hex).toBe("#00ff00");
    expect(Color.rgb(1.4, 1.6, 254.5).hex).toBe("#0102ff");
  });
});

describe("contrast maths", () => {
  it("matches the WCAG reference values", () => {
    expect(hex("#000").luminance).toBe(0);
    expect(hex("#fff").luminance).toBeCloseTo(1, 6);
    expect(hex("#fff").contrast(hex("#000"))).toBeCloseTo(21, 6);
    expect(hex("#000").contrast(hex("#fff"))).toBeCloseTo(21, 6);
    expect(hex("#777").contrast(hex("#fff"))).toBeCloseTo(4.48, 2);
    expect(hex("#2563eb").contrast(hex("#2563eb"))).toBe(1);
  });

  it("mixes toward another colour and clamps the weight", () => {
    expect(hex("#000").mix(hex("#fff"), 0.5).hex).toBe("#808080");
    expect(hex("#000").mix(hex("#fff"), -3).hex).toBe("#000000");
    expect(hex("#000").mix(hex("#fff"), 9).hex).toBe("#ffffff");
  });

  it("finds readable ink for every grey and for a sweep of random colours", () => {
    for (let v = 0; v <= 255; v += 1) {
      const bg = Color.rgb(v, v, v);
      expect(Palette.readableOn(bg).contrast(bg)).toBeGreaterThanOrEqual(AA_TEXT);
    }
    for (const bg of colours(500)) expect(Palette.readableOn(bg).contrast(bg)).toBeGreaterThanOrEqual(AA_TEXT);
  });

  it("ensure keeps passing colours and repairs failing ones", () => {
    expect(Palette.ensure(hex("#111827"), hex("#fff")).hex).toBe("#111827");
    const fixed = Palette.ensure(hex("#9ca3af"), hex("#fff"));
    expect(fixed.contrast(hex("#fff"))).toBeGreaterThanOrEqual(AA_TEXT);
    // Same colour on itself is the worst case and still ends up readable.
    expect(Palette.ensure(hex("#808080"), hex("#808080")).contrast(hex("#808080"))).toBeGreaterThanOrEqual(AA_TEXT);
    expect(Palette.ensure(hex("#ff0000"), hex("#fff"), AA_UI).contrast(hex("#fff"))).toBeGreaterThanOrEqual(AA_UI);
  });
});

describe("Palette", () => {
  const schemes: Scheme[] = ["light", "dark"];

  it.each(schemes)("defaults read well in the %s scheme", (scheme) => {
    checkReadable(new Palette({}, scheme).tokens());
  });

  it("fixes the reported bug: dark text on a dark bot bubble", () => {
    // The owner's look: dark text colour, theme auto, a visitor in dark mode.
    const tokens = new Palette({ accent: hex("#2563eb"), background: hex("#ffffff"), text: hex("#111827") }, "dark").tokens();
    expect(hex(tokens["--scb-bot"]!).luminance).toBeLessThan(0.1);
    expect(hex(tokens["--scb-bot-text"]!).contrast(hex(tokens["--scb-bot"]!))).toBeGreaterThanOrEqual(AA_TEXT);
    checkReadable(tokens);
  });

  it("uses tuned light colours when a dark background is set for the light scheme", () => {
    const tokens = new Palette({ background: hex("#262a33"), text: hex("#e5e7eb") }, "light").tokens();
    expect(tokens["--scb-bg"]).toBe("#ffffff");
    expect(hex(tokens["--scb-bot"]!).luminance).toBeGreaterThan(0.8);
    checkReadable(tokens);
  });

  it("honours a dark background in the dark scheme", () => {
    const tokens = new Palette({ background: hex("#262a33"), text: hex("#e5e7eb") }, "dark").tokens();
    expect(tokens["--scb-bg"]).toBe("#262a33");
    expect(tokens["--scb-text"]).toBe("#e5e7eb");
    checkReadable(tokens);
  });

  it.each([
    ["white accent on white", { accent: "#ffffff", background: "#ffffff", text: "#ffffff" }],
    ["black everything", { accent: "#000000", background: "#000000", text: "#000000" }],
    ["mid grey accent", { accent: "#777777", background: "#888888", text: "#999999" }],
    ["neon yellow accent", { accent: "#ffff00", background: "#fafafa", text: "#ffff66" }],
    ["accent equal to text", { accent: "#111827", background: "#ffffff", text: "#111827" }],
  ])("stays readable with an absurd look: %s", (_name, look) => {
    for (const scheme of schemes) {
      checkReadable(new Palette({ accent: hex(look.accent), background: hex(look.background), text: hex(look.text) }, scheme).tokens());
    }
  });

  it("stays readable for hundreds of random looks in both schemes", () => {
    const pool = Array.from(colours(600));
    for (let i = 0; i + 2 < pool.length; i += 3) {
      for (const scheme of schemes) {
        checkReadable(new Palette({ accent: pool[i], background: pool[i + 1], text: pool[i + 2] }, scheme).tokens());
      }
    }
  });

  it("picks the text colour on the accent by contrast", () => {
    expect(new Palette({ accent: hex("#1d4ed8") }, "light").tokens()["--scb-on-accent"]).toBe("#ffffff");
    expect(new Palette({ accent: hex("#fde047") }, "light").tokens()["--scb-on-accent"]).toBe("#111827");
  });

  it("only emits hex values, so nothing else can reach the stylesheet", () => {
    for (const scheme of schemes) {
      for (const value of Object.values(new Palette({ accent: hex("#abc") }, scheme).tokens())) {
        expect(value).toMatch(/^#[0-9a-f]{6}$/);
      }
    }
  });
});
