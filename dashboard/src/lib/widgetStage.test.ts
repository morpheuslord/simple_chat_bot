import { fireEvent } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BotForm } from "./botForm";
import { WidgetBridge, WidgetStage, type PreviewContent, type PreviewView } from "./widgetStage";

const content = (change: (c: PreviewContent) => void = () => undefined): PreviewContent => {
  const c: PreviewContent = { look: BotForm.defaultLook(), greeting: "Hello there", logoUrl: null, bubbleIconUrl: null, cta: null, maxMessageChars: 500 };
  change(c);
  return c;
};
const view = (change: Partial<PreviewView> = {}): PreviewView => ({ state: "open", scheme: "light", device: "desktop", chat: "empty", ...change });

/** A stage in the test document. jsdom never loads srcdoc, so tests fire the load event themselves. */
function stage(onState = vi.fn()) {
  const box = document.body.appendChild(document.createElement("div"));
  const page = box.appendChild(document.createElement("div"));
  const frame = page.appendChild(document.createElement("iframe"));
  const s = new WidgetStage(box, page, frame, onState);
  fireEvent.load(frame);
  const doc = () => frame.contentDocument!;
  return { s, box, page, frame, doc, onState };
}

afterEach(() => {
  document.body.replaceChildren();
});

describe("WidgetBridge", () => {
  it("hands the widget the look the way the embed page does", () => {
    const c = content((x) => {
      x.look.bubble_position = "bottom-left";
      x.look.colors.bot_bubble = "#EEEEEE";
      x.logoUrl = "/api/v1/media/logo-1";
      x.bubbleIconUrl = "/api/v1/media/icon-1";
    });
    const look = WidgetBridge.widgetLook(c, view());
    expect(look.bubble_position).toBe("left");
    expect(look.colors).toEqual({ accent: "#3341D6", background: "#FFFFFF", text: "#111827", bot_bubble: "#EEEEEE" });
    expect(look.logo_url).toBe("/api/v1/media/logo-1");
    expect(look.bubble_icon_url).toBe("/api/v1/media/icon-1");
    expect(look).not.toHaveProperty("greeting");
    expect(look).not.toHaveProperty("privacy_notice");
    expect(WidgetBridge.widgetLook(content(), view()).bubble_position).toBe("right");
  });

  it("lets a fixed bot theme win over the preview scheme", () => {
    const look = BotForm.defaultLook();
    expect(WidgetBridge.theme(look, "dark")).toBe("dark");
    expect(WidgetBridge.theme(look, "auto")).toBe("auto");
    look.theme = "light";
    expect(WidgetBridge.theme(look, "dark")).toBe("light");
  });

  it("puts the greeting and privacy notice in messages and guards the message limit", () => {
    const c = content((x) => (x.maxMessageChars = Number.NaN));
    const config = WidgetBridge.config(c, view());
    expect(config.messages).toEqual({ greeting: "Hello there", privacy_notice: c.look.privacy_notice });
    expect(config.max_message_chars).toBe(500);
    expect(WidgetBridge.config(content((x) => (x.maxMessageChars = 40)), view()).max_message_chars).toBe(40);
  });

  it("derives the optional colours with the widget's own palette", () => {
    const look = BotForm.defaultLook();
    const light = WidgetBridge.derivedColors(look, "light");
    // Margin: in light the visitor bubble falls back to the ink (text) colour; the other two are tints of the surface.
    expect(light.user_bubble.toLowerCase()).toBe("#111827");
    // In dark the ink is light, so the accent carries the visitor's bubble.
    expect(WidgetBridge.derivedColors(look, "dark").user_bubble.toLowerCase()).toBe("#3341d6");
    expect(light.bot_bubble).toMatch(/^#[0-9a-f]{6}$/i);
    expect(light.header_background).toMatch(/^#[0-9a-f]{6}$/i);
    expect(WidgetBridge.derivedColors(look, "dark").bot_bubble).not.toBe(light.bot_bubble);
    // Junk colours fall back to the widget defaults rather than throwing.
    look.colors.accent = "nope";
    expect(WidgetBridge.derivedColors(look, "dark").user_bubble.toLowerCase()).toBe("#3341d6");
  });

  it("builds a srcdoc with the stylesheet and no scripts", () => {
    const html = WidgetBridge.srcdoc();
    expect(html.startsWith("<!doctype html>")).toBe(true);
    expect(html).toContain("<style>");
    expect(html).not.toMatch(/<script/i);
  });
});

describe("WidgetStage", () => {
  it("waits for the frame to load, then shows the open panel with greeting and starter chips", () => {
    const box = document.body.appendChild(document.createElement("div"));
    const page = box.appendChild(document.createElement("div"));
    const frame = page.appendChild(document.createElement("iframe"));
    const s = new WidgetStage(box, page, frame, vi.fn());
    s.show(content((c) => (c.look.starter_questions = ["Pricing?", "Hours?"])), view());
    expect(frame.contentDocument?.querySelector(".scb-root")).toBeNull();
    fireEvent.load(frame);
    const root = frame.contentDocument!.querySelector(".scb-root")!;
    expect(root.getAttribute("data-open")).toBe("true");
    expect(frame.contentDocument!.querySelector(".scb-log")!.textContent).toContain("Hello there");
    expect([...frame.contentDocument!.querySelectorAll(".scb-starter")].map((b) => b.textContent)).toEqual(["Pricing?", "Hours?"]);
    // Focus stays in the editor.
    expect(frame.contentDocument!.activeElement).not.toBe(frame.contentDocument!.querySelector("textarea"));
    s.destroy();
    expect(frame.contentDocument!.querySelector(".scb-root")).toBeNull();
  });

  it("shows the closed launcher with the look's variants", () => {
    const { s, doc, frame } = stage();
    s.show(
      content((c) => {
        c.look.launcher = { ...c.look.launcher, shape: "pill", label: "Ask us", icon: "help", size: 64 };
        c.look.typography.font = "serif";
        c.look.shape.density = "compact";
      }),
      view({ state: "launcher" }),
    );
    const root = doc().querySelector<HTMLElement>(".scb-root")!;
    expect(root.dataset.open).toBe("false");
    expect(root.dataset.launcher).toBe("pill");
    expect(root.dataset.font).toBe("serif");
    expect(root.dataset.density).toBe("compact");
    expect(root.style.getPropertyValue("--scb-launcher-size")).toBe("64px");
    expect(doc().querySelector(".scb-launcher-label")?.textContent).toBe("Ask us");
    expect(doc().querySelector<HTMLElement>(".scb-panel")!.hidden).toBe(true);
    // Placed like the loader would: closed frame at the margin from the corner.
    expect(frame.style.right).toBe("12px");
    expect(frame.style.bottom).toBe("12px");
  });

  it("puts the frame on the left for a bottom-left bot", () => {
    const { s, frame } = stage();
    s.show(content((c) => (c.look.bubble_position = "bottom-left")), view({ state: "launcher" }));
    expect(frame.style.left).toBe("12px");
    expect(frame.style.right).toBe("auto");
  });

  it("shows the teaser at once, and nothing when there is no teaser text", () => {
    const { s, doc } = stage();
    s.show(content((c) => (c.look.launcher.teaser = "Need a hand?")), view({ state: "teaser" }));
    expect(doc().querySelector(".scb-teaser-text")?.textContent).toBe("Need a hand?");
    s.show(content(), view({ state: "teaser" }));
    expect(doc().querySelector(".scb-teaser")).toBeNull();
    expect(WidgetStage.hasTeaser(content((c) => (c.look.launcher.teaser = "   ")).look)).toBe(false);
  });

  it("plays a sample conversation with the call to action as a link", () => {
    const { s, doc } = stage();
    s.show(
      content((c) => {
        c.cta = { label: "Book a demo", url: "https://example.com/demo" };
        c.look.starter_questions = ["Hidden after the visitor speaks"];
      }),
      view({ chat: "sample" }),
    );
    const log = doc().querySelector(".scb-log")!;
    expect(log.querySelectorAll(".scb-user")).toHaveLength(2);
    expect(log.querySelector('a[href="https://example.com/demo"]')).not.toBeNull();
    expect(log.querySelector(".scb-starter")).toBeNull();
  });

  it("never turns a non-https call to action into a link", () => {
    const { s, doc } = stage();
    s.show(content((c) => (c.cta = { label: "Mail", url: "mailto:x@example.com" })), view({ chat: "sample" }));
    expect(doc().querySelector(".scb-log a")).toBeNull();
  });

  it("uses the uploaded logo and bubble icon from the dashboard's origin", () => {
    const { s, doc } = stage();
    s.show(content((c) => ((c.logoUrl = "/api/v1/media/logo-1"), (c.bubbleIconUrl = "/api/v1/media/icon-1"))), view({ state: "launcher" }));
    expect(doc().querySelector<HTMLImageElement>(".scb-avatar-lg img")?.src).toBe(`${window.location.origin}/api/v1/media/logo-1`);
    expect(doc().querySelector<HTMLImageElement>("img.scb-launcher-open")?.src).toBe(`${window.location.origin}/api/v1/media/icon-1`);
  });

  it("refuses images from another origin, like the widget does", () => {
    const { s, doc } = stage();
    s.show(content((c) => ((c.logoUrl = "https://evil.example.com/x.png"), (c.bubbleIconUrl = "javascript:alert(1)"))), view({ state: "launcher" }));
    expect(doc().querySelector(".scb-avatar-lg img")).toBeNull();
    expect(doc().querySelector("img.scb-launcher-open")).toBeNull();
    // Without a usable logo the avatar shows the Margin mark instead.
    expect(doc().querySelector(".scb-avatar-lg .scb-avatar-mark")).not.toBeNull();
  });

  it("renders hostile text as text", () => {
    const { s, doc } = stage();
    s.show(
      content((c) => {
        c.look.title = '<img src=x onerror="alert(1)">';
        c.greeting = "<script>alert(1)</script>";
        c.look.starter_questions = ["<b>bold</b>"];
      }),
      view(),
    );
    expect(doc().querySelector("script, b, img[src='x']")).toBeNull();
    expect(doc().querySelector(".scb-title")?.textContent).toBe('<img src=x onerror="alert(1)">');
  });

  it("goes full screen on the phone frame", () => {
    const { s, doc, frame, page } = stage();
    s.show(content(), view({ device: "mobile" }));
    expect(doc().querySelector(".scb-root")?.hasAttribute("data-compact")).toBe(true);
    expect(frame.style.width).toBe("100%");
    expect(page.style.width).toBe("360px");
    expect(page.dataset.device).toBe("mobile");
  });

  it("reports state changes made inside the preview, but not its own scripted ones", () => {
    const onState = vi.fn();
    const { s, doc } = stage(onState);
    s.show(content(), view({ state: "open" }));
    expect(onState).not.toHaveBeenCalled();
    s.show(content(), view({ state: "launcher" }));
    fireEvent.click(doc().querySelector(".scb-launcher")!);
    expect(onState).toHaveBeenLastCalledWith("open");
    s.show(content(), view({ state: "open" }));
    // jsdom has matchMedia (no reduced motion), so the widget reports the
    // close once its fold-away animation timer has run.
    vi.useFakeTimers();
    try {
      fireEvent.click(doc().querySelector(".scb-close")!);
      vi.runOnlyPendingTimers();
      expect(onState).toHaveBeenLastCalledWith("launcher");
    } finally {
      vi.useRealTimers();
    }
  });

  it("answers a typed message with a preview note instead of sending it", () => {
    const { s, doc } = stage();
    s.show(content(), view());
    const input = doc().querySelector("textarea")!;
    input.value = "Is anyone there?";
    fireEvent.input(input);
    fireEvent.submit(doc().querySelector("form")!);
    const users = doc().querySelectorAll(".scb-user");
    expect(users[users.length - 1]?.textContent).toContain("Is anyone there?");
    expect(doc().querySelector(".scb-log")!.textContent).toContain("This is a preview");
    expect(input.value).toBe("");
  });

  it("survives a look full of junk without throwing", () => {
    const { s, doc } = stage();
    const junk = content((c) => {
      const l = c.look as unknown as Record<string, unknown>;
      l.panel = { width: Number.NaN, height: -5, offset_x: "x", offset_y: 1e9 };
      l.launcher = null;
      l.colors = { accent: "not a colour", background: "", text: "#12" };
      l.starter_questions = "nope";
    });
    expect(() => s.show(junk, view())).not.toThrow();
    expect(doc().querySelector(".scb-root")).not.toBeNull();
  });

  it("scales the page to the width it is given", () => {
    const { s, page, box } = stage();
    s.show(content(), view());
    s.fit(222);
    expect(page.style.transform).toMatch(/^scale\(0\.\d+\)$/);
    expect(Number.parseFloat(box.style.height)).toBeGreaterThan(0);
    s.fit(5000);
    expect(page.style.transform).toBe("");
    s.fit(0);
    expect(page.style.transform).toBe("");
  });
});
