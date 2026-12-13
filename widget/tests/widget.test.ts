import { beforeEach, describe, expect, it, vi } from "vitest";
import { HostBridge } from "../src/widget/HostBridge";
import { Color } from "../src/widget/Palette";
import { Widget } from "../src/widget/Widget";
import { FakeServer, installTurnstile, makeConfig, settle } from "./support";

function setConfig(config: unknown, raw?: string): void {
  document.getElementById("scb-config")?.remove();
  const s = document.createElement("script");
  s.type = "application/json";
  s.id = "scb-config";
  s.textContent = raw ?? JSON.stringify(config);
  document.head.appendChild(s);
}

function setReferrer(value: string): void {
  Object.defineProperty(document, "referrer", { value, configurable: true });
}

function fakeWin(opts: { ancestors?: string[] | null; search?: string; parent?: unknown } = {}): Window {
  const win = {
    document,
    location: { search: opts.search ?? "", ancestorOrigins: opts.ancestors === null ? undefined : (opts.ancestors ?? []) },
    addEventListener: vi.fn(),
  } as unknown as { parent: unknown };
  win.parent = opts.parent ?? win;
  return win as unknown as Window;
}

const mount = (win: Window, server = new FakeServer()) => ({ controller: new Widget(win, server.fetch).mount(), server });

beforeEach(() => {
  document.body.replaceChildren();
  document.head.replaceChildren();
  window.sessionStorage.clear();
  installTurnstile("pass");
  setReferrer("");
});

describe("Widget origin checks", () => {
  it("mounts when an allowed ancestor is present", () => {
    setConfig(makeConfig());
    expect(mount(fakeWin({ ancestors: ["https://www.example.com"] })).controller).not.toBeNull();
    expect(document.querySelector(".scb-root")).not.toBeNull();
  });

  it("mounts without ancestorOrigins when the referrer is allowed", () => {
    setConfig(makeConfig());
    setReferrer("https://www.example.com/pricing");
    expect(mount(fakeWin({ ancestors: null })).controller).not.toBeNull();
  });

  it.each([
    ["lookalike ancestor", ["https://www.example.com.evil.com"], ""],
    ["foreign ancestor", ["https://evil.com"], "https://www.example.com/"],
    ["null ancestor", ["null"], ""],
    ["no ancestor info and no referrer", null, ""],
    ["lookalike referrer only", null, "https://www.example.com.evil.com/"],
    ["empty ancestors and no referrer", [], ""],
    ["foreign referrer", null, "https://evil.com/"],
  ])("stays inert: %s", async (_n, ancestors, referrer) => {
    setConfig(makeConfig());
    setReferrer(referrer);
    const { controller, server } = mount(fakeWin({ ancestors }));
    await settle();
    expect(controller).toBeNull();
    expect(document.querySelector(".scb-root")).toBeNull();
    expect(server.calls).toHaveLength(0);
    expect(document.head.querySelectorAll("script[src]")).toHaveLength(0);
  });

  it("stays inert with no config, broken json, or wrong shape", () => {
    for (const raw of [undefined, "{broken", "null", "[]", '{"bot_id":1}', '{"bot_id":"b","ticket":"t"}']) {
      document.head.replaceChildren();
      if (raw !== undefined) setConfig(null, raw);
      expect(mount(fakeWin({ ancestors: ["https://www.example.com"] })).controller).toBeNull();
    }
  });
});

describe("Widget look and config", () => {
  const open = (look: unknown, extra: Record<string, unknown> = {}, search = "") => {
    document.body.replaceChildren();
    setConfig({ ...makeConfig(), look, ...extra });
    mount(fakeWin({ ancestors: ["https://www.example.com"], search }));
    return document.querySelector<HTMLElement>(".scb-root")!;
  };

  const token = (root: HTMLElement, name: string): Color => Color.parse(root.style.getPropertyValue(name))!;

  it("applies valid colours, theme and text, fixing unreadable text", () => {
    const root = open({ title: "Acme", theme: "dark", placeholder: "Ask", colors: { accent: "#aabbcc", background: "rgb(1, 2, 3)", text: "hsl(10 20% 30%)" } });
    expect(root.style.getPropertyValue("--scb-accent")).toBe("#aabbcc");
    expect(root.style.getPropertyValue("--scb-bg")).toBe("#010203");
    // Dark brown text on a near-black background is swapped for readable text.
    expect(token(root, "--scb-text").contrast(token(root, "--scb-bg"))).toBeGreaterThanOrEqual(4.5);
    expect(token(root, "--scb-on-accent").contrast(token(root, "--scb-accent"))).toBeGreaterThanOrEqual(4.5);
    expect(root.dataset.theme).toBe("dark");
    expect(root.dataset.scheme).toBe("dark");
    expect(root.querySelector("textarea")?.placeholder).toBe("Ask");
  });

  it("keeps the owner's colours when they already read well", () => {
    const root = open({ theme: "light", colors: { accent: "#0b5cad", background: "#fdfdfb", text: "#1d2430" } });
    expect(root.style.getPropertyValue("--scb-bg")).toBe("#fdfdfb");
    expect(root.style.getPropertyValue("--scb-text")).toBe("#1d2430");
    expect(root.style.getPropertyValue("--scb-on-accent")).toBe("#ffffff");
  });

  it("resolves named colours through the browser", () => {
    const root = open({ theme: "light", colors: { accent: "rebeccapurple" } });
    expect(root.style.getPropertyValue("--scb-accent")).toBe("#663399");
  });

  it("rejects css injection in colours", () => {
    const root = open({
      colors: {
        accent: "red; background: url(https://evil.example/x)",
        background: "url(https://evil.example/x)",
        text: "expression(alert(1))",
      },
    });
    // Rejected values fall back to the Margin defaults.
    expect(root.style.getPropertyValue("--scb-accent")).toBe("#3341d6");
    expect(root.style.getPropertyValue("--scb-bg")).toBe("#ffffff");
    expect(root.style.getPropertyValue("--scb-text")).toBe("#1c2030");
    expect(root.getAttribute("style") ?? "").not.toContain("evil");
    expect(root.getAttribute("style") ?? "").not.toContain("url(");
  });

  it("treats title, placeholder, greeting and privacy text as text only", () => {
    const evil = '<img src=x onerror="alert(1)"><script>alert(1)</script>';
    const root = open({ title: evil, placeholder: evil }, { messages: { greeting: evil, privacy_notice: evil } });
    expect(root.querySelector("img, script")).toBeNull();
    expect(root.querySelector(".scb-title")?.textContent).toBe(evil.slice(0, 80));
    expect(root.querySelector(".scb-privacy")?.textContent).toBe(evil);
    expect(root.querySelector(".scb-msg")?.textContent).toBe(evil);
  });

  it("falls back to auto theme and a default title for junk values", () => {
    const root = open({ theme: "<x>", title: 42, colors: "nope", placeholder: {} });
    expect(root.dataset.theme).toBe("auto");
    expect(root.querySelector(".scb-title")?.textContent).toBe("Chat");
  });

  it("only uses logos served from the chat origin", () => {
    expect(open({ logo_url: "javascript:alert(1)" }).querySelector(".scb-logo")).toBeNull();
    expect(open({ logo_url: "https://evil.example/logo.png" }).querySelector(".scb-logo")).toBeNull();
    expect(open({ logo_media_id: "m1" }).querySelector(".scb-logo")?.getAttribute("src")).toContain("/media/b_test/logo");
  });

  it("shows the bubble icon on the launcher, else the default icon", () => {
    const launcher = (look: Record<string, unknown>) => {
      document.body.replaceChildren();
      return open(look, {}, "?mode=bubble").querySelector(".scb-launcher")!;
    };
    const withIcon = launcher({ bubble_icon_url: "/media/b_test/bubble-icon", logo_media_id: "m1" });
    expect(withIcon.querySelector("img")?.getAttribute("src")).toContain("/media/b_test/bubble-icon");
    expect(withIcon.querySelector("svg.scb-launcher-open")).toBeNull();
    // The close icon is always there for the open state.
    expect(withIcon.querySelector("svg.scb-launcher-close")).not.toBeNull();
    // A logo alone does not replace the default bubble icon.
    const logoOnly = launcher({ logo_media_id: "m1" });
    expect(logoOnly.querySelector("img")).toBeNull();
    expect(logoOnly.querySelector("svg.scb-launcher-open")).not.toBeNull();
    for (const bad of ["javascript:alert(1)", "https://evil.example/i.png", "", 42, null, { url: "/x" }]) {
      const fallback = launcher({ bubble_icon_url: bad });
      expect(fallback.querySelector("img")).toBeNull();
      expect(fallback.querySelector("svg.scb-launcher-open")).not.toBeNull();
    }
  });

  it("puts the launcher on the configured side", () => {
    expect(open({ bubble_position: "left" }, {}, "?mode=bubble").dataset.side).toBe("left");
    document.body.replaceChildren();
    expect(open({ bubble_position: "<x>" }, {}, "?mode=bubble").dataset.side).toBe("right");
  });

  it("uses panel mode by default and bubble mode on request", () => {
    expect(open({}).dataset.mode).toBe("panel");
    document.body.replaceChildren();
    const bubble = open({}, {}, "?mode=bubble");
    expect(bubble.dataset.mode).toBe("bubble");
    expect(bubble.querySelector(".scb-launcher")).not.toBeNull();
    document.body.replaceChildren();
    expect(open({}, {}, "?mode=<script>").dataset.mode).toBe("panel");
  });

  it.each([[-5, 1], [0, 1], ["abc", 500], [1e9, 2000], [1.5, 500], [null, 500]])("clamps max_message_chars %j to %j", (input, expected) => {
    setConfig({ ...makeConfig(), max_message_chars: input });
    expect(Widget.readConfig(document)?.max_message_chars).toBe(expected);
  });

  it("tells the host page the bubble frame it needs, at the exact origin", () => {
    const parent = { postMessage: vi.fn() };
    setConfig({ ...makeConfig(), look: { panel: { width: 440 }, bubble_position: "left" } });
    mount(fakeWin({ ancestors: ["https://www.example.com"], search: "?mode=bubble", parent }));
    expect(parent.postMessage).toHaveBeenCalledWith(
      expect.objectContaining({ type: "scb:layout", side: "left", open_width: 464, closed_width: 80 }),
      "https://www.example.com",
    );
  });

  it("tolerates a missing look and missing messages", () => {
    setConfig({ bot_id: "b", ticket: "t", allowed_origins: ["https://www.example.com"] });
    const cfg = Widget.readConfig(document);
    expect(cfg?.look).toEqual({});
    expect(cfg?.messages).toEqual({ greeting: "", privacy_notice: "" });
    expect(cfg?.diagrams).toBe(true);
  });

  it("keeps the bot's diagrams setting", () => {
    setConfig({ ...makeConfig(), diagrams: false });
    expect(Widget.readConfig(document)?.diagrams).toBe(false);
    setConfig({ ...makeConfig(), diagrams: true });
    expect(Widget.readConfig(document)?.diagrams).toBe(true);
    setConfig({ ...makeConfig(), diagrams: "no" });
    expect(Widget.readConfig(document)?.diagrams).toBe(true);
  });
});

describe("HostBridge", () => {
  function bridgeWin() {
    const parent = { postMessage: vi.fn() };
    let handler: (e: MessageEvent) => void = () => undefined;
    const win = {
      parent,
      addEventListener: (_t: string, h: (e: MessageEvent) => void) => {
        handler = h;
      },
    } as unknown as Window;
    return { parent, win, fire: (e: Partial<MessageEvent>) => handler(e as MessageEvent) };
  }

  it("posts to the exact parent origin, never a wildcard", () => {
    const { parent, win } = bridgeWin();
    new HostBridge("https://www.example.com", win).post("scb:open");
    expect(parent.postMessage).toHaveBeenCalledWith({ type: "scb:open" }, "https://www.example.com");
  });

  it("sends the frame layout with whole-pixel numbers", () => {
    const { parent, win } = bridgeWin();
    const frame = { side: "left" as const, margin_x: 12.4, margin_y: 0, closed_width: 80.6, closed_height: 80, open_width: 404, open_height: 680 };
    new HostBridge("https://www.example.com", win).post("scb:layout", frame);
    expect(parent.postMessage).toHaveBeenCalledWith(
      { type: "scb:layout", side: "left", margin_x: 12, margin_y: 0, closed_width: 81, closed_height: 80, open_width: 404, open_height: 680 },
      "https://www.example.com",
    );
  });

  it("does nothing when the parent origin is unknown or we are top level", () => {
    const { parent, win } = bridgeWin();
    new HostBridge(null, win).post("scb:open");
    expect(parent.postMessage).not.toHaveBeenCalled();
    const top = { addEventListener: vi.fn() } as unknown as { parent: unknown };
    top.parent = top;
    new HostBridge("https://x.com", top as unknown as Window).post("scb:close");
  });

  it("accepts toggle only from the parent at the exact origin", () => {
    const { parent, win, fire } = bridgeWin();
    const toggle = vi.fn();
    new HostBridge("https://www.example.com", win).listen(toggle);
    fire({ origin: "https://evil.com", source: parent as unknown as MessageEventSource, data: { type: "scb:toggle" } });
    fire({ origin: "https://www.example.com.evil.com", source: parent as unknown as MessageEventSource, data: { type: "scb:toggle" } });
    fire({ origin: "https://www.example.com", source: null, data: { type: "scb:toggle" } });
    fire({ origin: "https://www.example.com", source: parent as unknown as MessageEventSource, data: "scb:toggle" });
    fire({ origin: "https://www.example.com", source: parent as unknown as MessageEventSource, data: { type: "other" } });
    expect(toggle).not.toHaveBeenCalled();
    fire({ origin: "https://www.example.com", source: parent as unknown as MessageEventSource, data: { type: "scb:toggle" } });
    expect(toggle).toHaveBeenCalledTimes(1);
  });
});
