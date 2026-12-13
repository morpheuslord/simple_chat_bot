import { afterEach, describe, expect, it, vi } from "vitest";
import { MARK_BUBBLE, MARK_DOT, MARK_VIEWBOX } from "../src/widget/Brand";
import { ChatPanel, type PanelEvents, type PanelMode } from "../src/widget/ChatPanel";
import type { BotLook } from "../src/widget/types";
import { buildHarness, makeConfig, settle } from "./support";

// jsdom has no matchMedia; tests that need one install this stand-in.
function installMedia(matches: Record<string, boolean>) {
  const listeners: (() => void)[] = [];
  const lists: { query: string; matches: boolean }[] = [];
  const matchMedia = vi.fn((query: string) => {
    const list = {
      query,
      matches: matches[query] ?? false,
      addEventListener: (_t: string, fn: () => void) => listeners.push(fn),
      removeEventListener: vi.fn(),
    };
    lists.push(list);
    return list;
  });
  Object.defineProperty(window, "matchMedia", { value: matchMedia, configurable: true, writable: true });
  return {
    flip(query: string, value: boolean) {
      matches[query] = value;
      for (const list of lists) if (list.query === query) list.matches = value;
      for (const fn of listeners) fn();
    },
  };
}

const DARK = "(prefers-color-scheme: dark)";
const REDUCE = "(prefers-reduced-motion: reduce)";

function mountPanel(mode: PanelMode = "panel", look: BotLook = { title: "Acme Bot" }, max = 500) {
  document.body.replaceChildren();
  const host = document.body.appendChild(document.createElement("div"));
  const events: PanelEvents = { onSend: vi.fn(), onOpen: vi.fn(), onClose: vi.fn(), onLayout: vi.fn(), onTeaserDismiss: vi.fn() };
  const panel = new ChatPanel(host, makeConfig({ look, max_message_chars: max }), mode, events);
  const q = <T extends Element>(sel: string): T => host.querySelector<T>(sel)!;
  const type = (text: string): void => {
    const input = q<HTMLTextAreaElement>("textarea");
    input.value = text;
    input.dispatchEvent(new Event("input"));
  };
  return { host, panel, events, q, type, root: q<HTMLElement>(".scb-root") };
}

afterEach(() => {
  Reflect.deleteProperty(window, "matchMedia");
  vi.useRealTimers();
});

describe("composer", () => {
  it("offers Send only when there is text", () => {
    const { q, type } = mountPanel();
    const send = q<HTMLButtonElement>(".scb-send");
    expect(send.disabled).toBe(true);
    type("   \n ");
    expect(send.disabled).toBe(true);
    type("hello");
    expect(send.disabled).toBe(false);
    type("");
    expect(send.disabled).toBe(true);
  });

  it("is an icon button with an accessible name", () => {
    const send = mountPanel().q<HTMLButtonElement>(".scb-send");
    expect(send.getAttribute("aria-label")).toBe("Send message");
    expect(send.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    expect(send.textContent).toBe("");
  });

  it("shows a counter near the limit and blocks sending past it", () => {
    const { q, type, events } = mountPanel("panel", {}, 10);
    const counter = q<HTMLElement>(".scb-count");
    const send = q<HTMLButtonElement>(".scb-send");
    type("1234567");
    expect(counter.hidden).toBe(true);
    type("12345678");
    expect(counter.hidden).toBe(false);
    expect(counter.textContent).toBe("8 / 10");
    expect(counter.classList.contains("scb-over")).toBe(false);
    type("12345678901");
    expect(counter.textContent).toBe("11 / 10");
    expect(counter.classList.contains("scb-over")).toBe(true);
    expect(send.disabled).toBe(true);
    // Enter still reaches the controller, which explains the limit.
    q<HTMLTextAreaElement>("textarea").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", cancelable: true }));
    expect(events.onSend).toHaveBeenCalledWith("12345678901");
  });

  it("counts characters the way the controller does", () => {
    const { q, type } = mountPanel("panel", {}, 5);
    type("😀😀😀😀😀");
    expect(q(".scb-count").textContent).toBe("5 / 5");
    expect(q<HTMLButtonElement>(".scb-send").disabled).toBe(false);
  });

  it("links the counter to the input for screen readers", () => {
    const { q } = mountPanel();
    expect(q("textarea").getAttribute("aria-describedby")).toBe(q(".scb-count").id);
  });

  it("grows the input with its text, up to a cap", () => {
    const { q, type } = mountPanel();
    const input = q<HTMLTextAreaElement>("textarea");
    let height = 0;
    Object.defineProperty(input, "scrollHeight", { get: () => height, configurable: true });
    type("x");
    expect(input.style.height).toBe("");
    height = 64;
    type("x\ny\nz");
    expect(input.style.height).toBe("64px");
    height = 900;
    type("long");
    expect(input.style.height).toBe("132px");
  });

  it("clearing the input resets Send and the counter", () => {
    const { q, type, panel } = mountPanel("panel", {}, 10);
    type("123456789");
    panel.clearInput();
    expect(q<HTMLButtonElement>(".scb-send").disabled).toBe(true);
    expect(q<HTMLElement>(".scb-count").hidden).toBe(true);
  });

  it("Enter sends, Shift+Enter and IME composition do not", () => {
    const { q, type, events } = mountPanel();
    const input = q<HTMLTextAreaElement>("textarea");
    type("hi");
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", shiftKey: true, cancelable: true }));
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", isComposing: true, cancelable: true }));
    expect(events.onSend).not.toHaveBeenCalled();
    const enter = new KeyboardEvent("keydown", { key: "Enter", cancelable: true });
    input.dispatchEvent(enter);
    expect(enter.defaultPrevented).toBe(true);
    expect(events.onSend).toHaveBeenCalledWith("hi");
  });

  it("busy and blocked states keep Send disabled even with text", () => {
    const { q, type, panel } = mountPanel();
    type("hi");
    panel.setBusy(true);
    expect(q<HTMLButtonElement>(".scb-send").disabled).toBe(true);
    panel.setBusy(false);
    expect(q<HTMLButtonElement>(".scb-send").disabled).toBe(false);
    panel.setBlocked(true);
    expect(q<HTMLButtonElement>(".scb-send").disabled).toBe(true);
    expect(q<HTMLTextAreaElement>("textarea").disabled).toBe(true);
  });
});

describe("header and messages", () => {
  it("without a logo both avatars are the Margin solid mark, outside the message text", async () => {
    const h = buildHarness({ config: { look: { title: "Fieldline Sales Assistant" } } });
    await settle();
    const header = h.host.querySelector(".scb-avatar-lg.scb-avatar-brand svg.scb-avatar-mark");
    expect(header?.getAttribute("viewBox")).toBe(MARK_VIEWBOX);
    expect(header?.querySelector("path.scb-mark-bubble")?.getAttribute("d")).toBe(MARK_BUBBLE);
    expect(header?.querySelector("circle.scb-mark-dot")?.getAttribute("r")).toBe(String(MARK_DOT.r));
    expect(header?.getAttribute("aria-hidden")).toBe("true");
    expect(h.host.querySelector(".scb-bot .scb-avatar.scb-avatar-brand svg.scb-avatar-mark")).not.toBeNull();
    expect(h.texts()[0]).toBe("Hello there");
    expect(h.host.querySelector(".scb-presence")?.textContent).toBe("Usually replies instantly");
  });

  it("uses the logo for both avatars when there is one", () => {
    const { q, panel } = mountPanel("panel", { title: "Acme", logo_url: "/media/b_test/logo" });
    panel.addMessage("bot", "hi");
    expect(q(".scb-avatar-lg img.scb-logo")).not.toBeNull();
    expect(q(".scb-bot .scb-avatar img")?.getAttribute("alt")).toBe("");
    expect(q(".scb-avatar-brand")).toBeNull();
    expect(q(".scb-avatar svg")).toBeNull();
  });

  it("puts avatars only beside bot messages, and the typing dots too", () => {
    const { host, panel } = mountPanel();
    panel.addMessage("user", "q");
    panel.addMessage("system", "s");
    panel.addMessage("bot", "a");
    panel.showTyping(true);
    expect(host.querySelector(".scb-user .scb-avatar")).toBeNull();
    expect(host.querySelector(".scb-system .scb-avatar")).toBeNull();
    expect(host.querySelectorAll(".scb-bot .scb-avatar")).toHaveLength(2);
    expect(host.querySelectorAll(".scb-typing .scb-dot")).toHaveLength(3);
    expect(host.querySelector(".scb-typing")?.getAttribute("role")).toBe("status");
  });

  it("refusals look like any other reply", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(
      () =>
        new Response(
          JSON.stringify({ reply: "That's not something I can go into here.", label: "refused", images: [], messages_left: 5, notice: null }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
    );
    await h.send("secrets?");
    const rows = h.host.querySelectorAll(".scb-msg");
    expect(rows[rows.length - 1]?.className).toBe("scb-msg scb-bot");
  });

  it("opens the image preview inside the panel", async () => {
    const h = buildHarness({ mode: "bubble" });
    h.panel.open();
    await settle();
    h.server.queueChat(
      () =>
        new Response(
          JSON.stringify({ reply: "pic", label: "answered", images: [{ url: "/v1/media/i?sig=s", caption: "Ports" }], messages_left: 5, notice: null }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
    );
    await h.send("x");
    expect(h.host.querySelector(".scb-card figcaption")?.textContent).toBe("Ports");
    h.host.querySelector<HTMLButtonElement>(".scb-thumb")?.click();
    expect(h.host.querySelector(".scb-panel > .scb-lightbox")).not.toBeNull();
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Close image");
  });

  it("keeps focus in the image preview and gives it back when it closes", async () => {
    const h = buildHarness({ mode: "bubble" });
    h.panel.open();
    await settle();
    h.server.queueChat(
      () =>
        new Response(
          JSON.stringify({ reply: "pic", label: "answered", images: [{ url: "/v1/media/i?sig=s", caption: "Ports" }], messages_left: 5, notice: null }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
    );
    await h.send("x");
    const thumb = h.host.querySelector<HTMLButtonElement>(".scb-thumb");
    thumb?.focus();
    thumb?.click();
    const tab = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    document.dispatchEvent(tab);
    expect(tab.defaultPrevented).toBe(true);
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Close image");
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(h.host.querySelector(".scb-lightbox")).toBeNull();
    expect(document.activeElement).toBe(thumb);
    // Escape closed only the preview; the chat stays open.
    expect(h.panel.isOpen()).toBe(true);
    thumb?.click();
    h.host.querySelector<HTMLButtonElement>(".scb-lightbox-close")?.click();
    expect(document.activeElement).toBe(thumb);
  });
});

describe("launcher and panel", () => {
  it("the launcher toggles the chat and says what it will do", () => {
    const { q, events, root } = mountPanel("bubble");
    const launcher = q<HTMLButtonElement>(".scb-launcher");
    expect(launcher.getAttribute("aria-label")).toBe("Open chat: Acme Bot");
    expect(root.dataset.open).toBe("false");
    launcher.click();
    expect(root.dataset.open).toBe("true");
    expect(launcher.getAttribute("aria-label")).toBe("Close chat");
    expect(launcher.hidden).toBe(false);
    launcher.click();
    expect(root.dataset.open).toBe("false");
    expect(q<HTMLElement>(".scb-panel").hidden).toBe(true);
    expect(events.onOpen).toHaveBeenCalledTimes(1);
    expect(events.onClose).toHaveBeenCalledTimes(1);
  });

  it("the header close button closes the chat", () => {
    const { q, events, panel } = mountPanel("bubble");
    panel.open();
    q<HTMLButtonElement>(".scb-close").click();
    expect(panel.isOpen()).toBe(false);
    expect(events.onClose).toHaveBeenCalledTimes(1);
  });

  it("plays the closing animation before telling the host page", () => {
    installMedia({ [REDUCE]: false });
    vi.useFakeTimers();
    const { q, events, panel } = mountPanel("bubble");
    panel.open();
    panel.close();
    const box = q<HTMLElement>(".scb-panel");
    expect(box.hidden).toBe(false);
    expect(box.classList.contains("scb-leaving")).toBe(true);
    expect(events.onClose).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(q(".scb-launcher"));
    vi.advanceTimersByTime(200);
    expect(box.hidden).toBe(true);
    expect(box.classList.contains("scb-leaving")).toBe(false);
    expect(events.onClose).toHaveBeenCalledTimes(1);
  });

  it("reopening during the closing animation cancels it", () => {
    installMedia({ [REDUCE]: false });
    vi.useFakeTimers();
    const { q, events, panel } = mountPanel("bubble");
    panel.open();
    panel.close();
    panel.open();
    vi.advanceTimersByTime(500);
    expect(q<HTMLElement>(".scb-panel").hidden).toBe(false);
    expect(q<HTMLElement>(".scb-panel").classList.contains("scb-leaving")).toBe(false);
    expect(events.onClose).not.toHaveBeenCalled();
    expect(panel.isOpen()).toBe(true);
  });

  it("closes at once when the visitor prefers reduced motion", () => {
    installMedia({ [REDUCE]: true });
    const { q, events, panel } = mountPanel("bubble");
    panel.open();
    panel.close();
    expect(q<HTMLElement>(".scb-panel").hidden).toBe(true);
    expect(events.onClose).toHaveBeenCalledTimes(1);
  });

  it("destroy cancels a pending close", () => {
    installMedia({ [REDUCE]: false });
    vi.useFakeTimers();
    const { events, panel } = mountPanel("bubble");
    panel.open();
    panel.close();
    panel.destroy();
    vi.advanceTimersByTime(500);
    expect(events.onClose).not.toHaveBeenCalled();
  });

  it("uses the full-screen layout on phone-sized screens in bubble mode only", () => {
    const screen = vi.spyOn(Object.getPrototypeOf(window.screen) as Screen, "width", "get").mockReturnValue(390);
    expect(mountPanel("bubble").root.hasAttribute("data-compact")).toBe(true);
    expect(mountPanel("panel").root.hasAttribute("data-compact")).toBe(false);
    screen.mockReturnValue(1440);
    expect(mountPanel("bubble").root.hasAttribute("data-compact")).toBe(false);
  });
});

describe("theme", () => {
  it("auto follows the visitor's colour scheme, live", () => {
    const media = installMedia({ [DARK]: true });
    const { root } = mountPanel("bubble", { theme: "auto" });
    expect(root.dataset.scheme).toBe("dark");
    const darkBg = root.style.getPropertyValue("--scb-bg");
    media.flip(DARK, false);
    expect(root.dataset.scheme).toBe("light");
    expect(root.style.getPropertyValue("--scb-bg")).not.toBe(darkBg);
  });

  it("an explicit theme ignores the visitor's scheme", () => {
    installMedia({ [DARK]: true });
    expect(mountPanel("panel", { theme: "light" }).root.dataset.scheme).toBe("light");
    expect(mountPanel("panel", { theme: "dark" }).root.dataset.scheme).toBe("dark");
  });

  it("without matchMedia, auto means light", () => {
    expect(mountPanel("panel", { theme: "auto" }).root.dataset.scheme).toBe("light");
  });
});

describe("look options", () => {
  it("a bot without look options gets the Margin header, launcher and sizes", () => {
    const { root, q } = mountPanel("bubble");
    expect(root.dataset).toMatchObject({
      side: "right",
      font: "system",
      density: "comfortable",
      shadow: "soft",
      messages: "bubbles",
      header: "minimal",
      launcher: "circle",
    });
    expect(root.style.getPropertyValue("--scb-font-size")).toBe("15px");
    expect(root.style.getPropertyValue("--scb-launcher-size")).toBe("56px");
    expect(root.style.getPropertyValue("--scb-panel-radius")).toBe("16px");
    expect(root.style.getPropertyValue("--scb-bubble-radius")).toBe("16px");
    expect(root.style.getPropertyValue("--scb-accent")).toBe("#3341d6");
    expect(root.style.getPropertyValue("--scb-user")).toBe("#1c2030");
    expect(root.style.getPropertyValue("--scb-bot")).toBe("#f3f4f8");
    expect(q("svg.scb-launcher-open")?.getAttribute("data-icon")).toBe("chat");
    expect(q("svg.scb-launcher-open path.scb-mark-bubble")?.getAttribute("d")).toBe(MARK_BUBBLE);
    expect(q("svg.scb-launcher-open circle.scb-mark-dot")).not.toBeNull();
    expect(q(".scb-presence")?.textContent).toBe("Usually replies instantly");
    expect(q(".scb-header > .scb-avatar-lg")).not.toBeNull();
    expect(q(".scb-launcher-label")).toBeNull();
    expect(q(".scb-starters")).toBeNull();
    expect(q(".scb-teaser")).toBeNull();
  });

  it("applies typography, shape, density, shadow and message style as data and sizes", () => {
    const { root } = mountPanel("panel", {
      typography: { font: "serif", size: 17 },
      shape: { panel_radius: 4, bubble_radius: 0, message_style: "flat", density: "compact", shadow: "strong" },
    });
    expect(root.dataset).toMatchObject({ font: "serif", density: "compact", shadow: "strong", messages: "flat" });
    expect(root.style.getPropertyValue("--scb-font-size")).toBe("17px");
    expect(root.style.getPropertyValue("--scb-panel-radius")).toBe("4px");
    expect(root.style.getPropertyValue("--scb-bubble-radius")).toBe("0px");
    expect(root.style.getPropertyValue("--scb-room")).toBe("20px");
  });

  it("never lets look values smuggle CSS into the page", () => {
    const evil = "red; background: url(https://evil.example/x)";
    const { root } = mountPanel("bubble", {
      typography: { font: evil, size: evil },
      shape: { shadow: evil, panel_radius: evil },
      launcher: { shape: evil, size: evil },
      colors: { user_bubble: evil, bot_bubble: "url(x)", header_background: "expression(alert(1))" },
    } as unknown as BotLook);
    const style = root.getAttribute("style") ?? "";
    expect(style).not.toContain("evil");
    expect(style).not.toContain("url(");
    expect(root.dataset.font).toBe("system");
    // A rejected bubble colour falls back to Margin's ink bubble.
    expect(root.style.getPropertyValue("--scb-user")).toBe(root.style.getPropertyValue("--scb-text"));
  });

  it("applies the owner's bubble and header colours", () => {
    const { root } = mountPanel("panel", {
      theme: "light",
      colors: { accent: "#2563eb", user_bubble: "#0f766e", bot_bubble: "#fef3c7", header_background: "#111827" },
    });
    expect(root.style.getPropertyValue("--scb-user")).toBe("#0f766e");
    expect(root.style.getPropertyValue("--scb-bot")).toBe("#fef3c7");
    expect(root.style.getPropertyValue("--scb-tint")).toBe("#111827");
    expect(root.style.getPropertyValue("--scb-head-text")).not.toBe("#111827");
  });

  it.each(["solid", "gradient", "minimal"] as const)("renders the %s header style", (style) => {
    expect(mountPanel("panel", { header: { style } }).root.dataset.header).toBe(style);
  });

  it("shows the subtitle as text, hides it when empty, and can drop the avatar", () => {
    const custom = mountPanel("panel", { header: { subtitle: "<b>Fast</b> replies", show_avatar: false } });
    expect(custom.q(".scb-presence")?.textContent).toBe("<b>Fast</b> replies");
    expect(custom.q(".scb-presence b")).toBeNull();
    expect(custom.q(".scb-header .scb-avatar")).toBeNull();
    const bare = mountPanel("panel", { header: { subtitle: "" } });
    expect(bare.q(".scb-presence")).toBeNull();
    expect(bare.q(".scb-title")?.textContent).toBe("Chat");
  });

  it("message avatars stay when the header avatar is hidden", () => {
    const { panel, q } = mountPanel("panel", { header: { show_avatar: false } });
    panel.addMessage("bot", "Hi");
    expect(q(".scb-bot .scb-avatar")).not.toBeNull();
  });

  it.each(["chat", "sparkle", "help", "headset"] as const)("draws the %s launcher icon", (icon) => {
    const { q } = mountPanel("bubble", { launcher: { icon } });
    const paths = (svg: Element): string[] => Array.from(svg.querySelectorAll("path"), (p) => p.getAttribute("d") ?? "");
    const drawn = paths(q("svg.scb-launcher-open"));
    expect(drawn.length).toBeGreaterThan(0);
    const other = mountPanel("bubble", { launcher: { icon: icon === "chat" ? "help" : "chat" } });
    expect(paths(other.q("svg.scb-launcher-open"))).not.toEqual(drawn);
  });

  it("builds the mark from SVG elements, never from markup", () => {
    const { q } = mountPanel("bubble", {});
    const mark = q<SVGSVGElement>("svg.scb-launcher-open");
    expect(mark.namespaceURI).toBe("http://www.w3.org/2000/svg");
    expect(Array.from(mark.children, (c) => c.localName)).toEqual(["path", "circle"]);
    for (const child of Array.from(mark.children)) expect(child.namespaceURI).toBe("http://www.w3.org/2000/svg");
    // The close icon is still there for the open state.
    expect(q("svg.scb-launcher-close")).not.toBeNull();
  });

  it("an uploaded bubble icon wins over the icon preset", () => {
    const { q } = mountPanel("bubble", { bubble_icon_url: "/media/b_test/bubble-icon", launcher: { icon: "sparkle" } });
    expect(q("img.scb-launcher-open")).not.toBeNull();
    expect(q("svg.scb-launcher-open")).toBeNull();
  });

  it("shows the label on a pill only, as text", () => {
    const pill = mountPanel("bubble", { launcher: { shape: "pill", label: "<i>Ask</i> us" } });
    const launcher = pill.q<HTMLButtonElement>(".scb-launcher");
    expect(pill.root.dataset.launcher).toBe("pill");
    expect(launcher.hasAttribute("data-labelled")).toBe(true);
    expect(pill.q(".scb-launcher-label")?.textContent).toBe("<i>Ask</i> us");
    expect(pill.q(".scb-launcher i")).toBeNull();
    // The accessible name stays the action, not the label.
    expect(launcher.getAttribute("aria-label")).toBe("Open chat: Chat");
    const circle = mountPanel("bubble", { launcher: { shape: "circle", label: "Ask us" } });
    expect(circle.q(".scb-launcher-label")).toBeNull();
    expect(mountPanel("bubble", { launcher: { shape: "rounded-square" } }).root.dataset.launcher).toBe("rounded-square");
  });
});

describe("starter questions", () => {
  const STARTERS = { starter_questions: ["What does it cost?", "Is there a trial?"] };

  it("are not shown until offered, then sit last in the log as buttons", () => {
    const { panel, q, host } = mountPanel("panel", STARTERS);
    expect(q(".scb-starters")).toBeNull();
    panel.addMessage("bot", "Hello");
    panel.offerStarters();
    panel.offerStarters();
    const chips = Array.from(host.querySelectorAll<HTMLButtonElement>(".scb-starter"));
    expect(chips.map((c) => c.textContent)).toEqual(STARTERS.starter_questions);
    expect(chips.every((c) => c.type === "button")).toBe(true);
    expect(host.querySelectorAll(".scb-starters")).toHaveLength(1);
    expect(q(".scb-starters")?.getAttribute("aria-label")).toBe("Suggested questions");
    // A later bot or system line goes above them; they stay last.
    panel.addMessage("system", "Checking");
    expect(q(".scb-log")?.lastElementChild?.classList.contains("scb-starters")).toBe(true);
  });

  it("a click sends the question through the normal send path", () => {
    const { panel, q, events } = mountPanel("panel", STARTERS);
    panel.offerStarters();
    q<HTMLButtonElement>(".scb-starter").click();
    expect(events.onSend).toHaveBeenCalledWith("What does it cost?");
  });

  it("go away with the visitor's first message", () => {
    const { panel, q } = mountPanel("panel", STARTERS);
    panel.offerStarters();
    panel.addMessage("user", "Hi");
    expect(q(".scb-starters")).toBeNull();
    panel.offerStarters();
    // Offering again is the controller's call; the panel simply obeys.
    expect(q(".scb-starters")).not.toBeNull();
  });

  it("are disabled while busy and dropped for a blocked visitor", () => {
    const { panel, q, events } = mountPanel("panel", STARTERS);
    panel.offerStarters();
    panel.setBusy(true);
    const chip = q<HTMLButtonElement>(".scb-starter");
    expect(chip.disabled).toBe(true);
    chip.click();
    expect(events.onSend).not.toHaveBeenCalled();
    panel.setBusy(false);
    expect(chip.disabled).toBe(false);
    panel.setBlocked(true);
    expect(q(".scb-starters")).toBeNull();
    panel.offerStarters();
    expect(q(".scb-starters")).toBeNull();
  });

  it("nothing is offered without questions", () => {
    for (const starter_questions of [[], ["", "   "], undefined, "Pricing?"]) {
      const { panel, q } = mountPanel("panel", { starter_questions } as unknown as BotLook);
      panel.offerStarters();
      expect(q(".scb-starters")).toBeNull();
    }
  });
});

describe("teaser", () => {
  const TEASER = { launcher: { teaser: "Questions about pricing?", teaser_delay_s: 4 } };

  it("pops up after the delay and grows the frame to fit it", () => {
    vi.useFakeTimers();
    const { panel, q, events } = mountPanel("bubble", TEASER);
    panel.scheduleTeaser();
    vi.advanceTimersByTime(3999);
    expect(q(".scb-teaser")).toBeNull();
    vi.advanceTimersByTime(1);
    expect(q(".scb-teaser-text")?.textContent).toBe("Questions about pricing?");
    expect(q(".scb-teaser")?.getAttribute("role")).toBe("status");
    const layouts = vi.mocked(events.onLayout).mock.calls.map(([frame]) => frame);
    expect(layouts.at(0)).toMatchObject({ closed_width: 80, closed_height: 80 });
    expect(layouts.at(-1)).toMatchObject({ closed_width: 284 });
    expect(layouts.at(-1)!.closed_height).toBeGreaterThan(80);
  });

  it("dismissing it remembers the choice, shrinks the frame and returns focus", () => {
    vi.useFakeTimers();
    const { panel, q, events } = mountPanel("bubble", TEASER);
    panel.scheduleTeaser();
    vi.advanceTimersByTime(4000);
    q<HTMLButtonElement>(".scb-teaser-close").click();
    expect(q(".scb-teaser")).toBeNull();
    expect(events.onTeaserDismiss).toHaveBeenCalledTimes(1);
    expect(vi.mocked(events.onLayout).mock.calls.at(-1)?.[0]).toMatchObject({ closed_width: 80, closed_height: 80 });
    expect(document.activeElement).toBe(q(".scb-launcher"));
  });

  it("clicking it opens the chat", () => {
    vi.useFakeTimers();
    const { panel, q, events } = mountPanel("bubble", TEASER);
    panel.scheduleTeaser();
    vi.advanceTimersByTime(4000);
    q<HTMLButtonElement>(".scb-teaser-text").click();
    expect(panel.isOpen()).toBe(true);
    expect(q(".scb-teaser")).toBeNull();
    expect(events.onOpen).toHaveBeenCalledTimes(1);
    expect(events.onTeaserDismiss).not.toHaveBeenCalled();
  });

  it("never shows once the chat was opened, nor after destroy", () => {
    vi.useFakeTimers();
    const opened = mountPanel("bubble", TEASER);
    opened.panel.scheduleTeaser();
    opened.panel.open();
    vi.advanceTimersByTime(10_000);
    expect(opened.q(".scb-teaser")).toBeNull();
    const gone = mountPanel("bubble", TEASER);
    gone.panel.scheduleTeaser();
    gone.panel.destroy();
    vi.advanceTimersByTime(10_000);
    expect(gone.host.querySelector(".scb-teaser")).toBeNull();
  });

  it("is off in panel mode, without text, with a zero delay, and is scheduled only once", () => {
    vi.useFakeTimers();
    const cases: BotLook[] = [
      { launcher: { teaser: "", teaser_delay_s: 3 } },
      { launcher: { teaser: "Hi", teaser_delay_s: 0 } },
      { launcher: { teaser: "Hi", teaser_delay_s: -5 } },
    ];
    for (const look of cases) {
      const { panel, q } = mountPanel("bubble", look);
      panel.scheduleTeaser();
      vi.advanceTimersByTime(200_000);
      expect(q(".scb-teaser")).toBeNull();
    }
    const inline = mountPanel("panel", TEASER);
    inline.panel.scheduleTeaser();
    vi.advanceTimersByTime(10_000);
    expect(inline.q(".scb-teaser")).toBeNull();
    const twice = mountPanel("bubble", TEASER);
    twice.panel.scheduleTeaser();
    twice.panel.scheduleTeaser();
    vi.advanceTimersByTime(10_000);
    twice.panel.scheduleTeaser();
    vi.advanceTimersByTime(10_000);
    expect(twice.host.querySelectorAll(".scb-teaser")).toHaveLength(1);
  });
});

describe("frame layout", () => {
  it("bubble mode reports the original frame for a default look", () => {
    const { events } = mountPanel("bubble");
    expect(events.onLayout).toHaveBeenCalledTimes(1);
    expect(events.onLayout).toHaveBeenCalledWith({
      side: "right",
      margin_x: 12,
      margin_y: 12,
      closed_width: 80,
      closed_height: 80,
      open_width: 404,
      open_height: 680,
    });
  });

  it("follows the configured side, panel size and offsets", () => {
    const { events } = mountPanel("bubble", {
      bubble_position: "left",
      panel: { width: 440, height: 600, offset_x: 40, offset_y: 16 },
      launcher: { size: 64 },
    });
    expect(events.onLayout).toHaveBeenCalledWith({
      side: "left",
      margin_x: 28,
      margin_y: 4,
      closed_width: 88,
      closed_height: 88,
      open_width: 464,
      open_height: 12 + 64 + 12 + 600 + 12,
    });
  });

  it("assumes the widest pill until the label is laid out", () => {
    const { events } = mountPanel("bubble", { launcher: { shape: "pill", label: "Ask us anything" } });
    expect(vi.mocked(events.onLayout).mock.calls[0]?.[0].closed_width).toBe(264);
  });

  it("only reports changes, and never in panel mode", () => {
    const bubble = mountPanel("bubble");
    bubble.panel.open();
    bubble.panel.close();
    expect(bubble.events.onLayout).toHaveBeenCalledTimes(1);
    expect(mountPanel("panel").events.onLayout).not.toHaveBeenCalled();
  });
});

describe("notices", () => {
  it("shows a notice with one action that runs once and can be removed", () => {
    const { panel, host } = mountPanel();
    const run = vi.fn();
    const row = panel.addNotice("We could not reach the assistant.", "warn", { label: "Try now", run });
    expect(row.classList.contains("scb-notice")).toBe(true);
    expect(row.dataset.tone).toBe("warn");
    expect(row.querySelector(".scb-notice-text")?.textContent).toBe("We could not reach the assistant.");
    const button = row.querySelector<HTMLButtonElement>(".scb-notice-action")!;
    expect(button.type).toBe("button");
    button.click();
    button.click();
    expect(run).toHaveBeenCalledTimes(1);
    row.remove();
    expect(host.querySelector(".scb-notice")).toBeNull();
  });

  it("keeps notice text as text", () => {
    const { panel, host } = mountPanel();
    panel.addNotice('<img src=x onerror="alert(1)">');
    expect(host.querySelector(".scb-notice img")).toBeNull();
    expect(host.querySelector(".scb-notice-action")).toBeNull();
  });

  it("shows the slow line only while the typing dots show", () => {
    const { panel, host } = mountPanel();
    panel.setSlow("Still working");
    expect(host.querySelector(".scb-slow")).toBeNull();
    panel.showTyping(true);
    panel.setSlow("Still working");
    expect(host.querySelector(".scb-typing + .scb-slow")?.textContent).toBe("Still working");
    panel.addMessage("bot", "Done");
    expect(host.querySelector(".scb-slow")).toBeNull();
    expect(host.querySelector(".scb-typing")).toBeNull();
  });
});
