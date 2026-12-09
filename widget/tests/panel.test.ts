import { afterEach, describe, expect, it, vi } from "vitest";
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
  const events: PanelEvents = { onSend: vi.fn(), onOpen: vi.fn(), onClose: vi.fn() };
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
  it("shows a monogram from the title, outside the message text", async () => {
    const h = buildHarness({ config: { look: { title: "Fieldline Sales Assistant" } } });
    await settle();
    expect(h.host.querySelector<HTMLElement>(".scb-avatar-lg")?.dataset.initials).toBe("FS");
    expect(h.host.querySelector<HTMLElement>(".scb-bot .scb-avatar")?.dataset.initials).toBe("FS");
    expect(h.texts()[0]).toBe("Hello there");
    expect(h.host.querySelector(".scb-presence")?.textContent).toBe("Usually replies instantly");
  });

  it.each([
    ["Chat with us", "C"],
    ["acme", "A"],
    ["  ", "C"],
    ["¡Hola Mundo!", "HM"],
    ["日本 Support", "日S"],
    ["!!! ???", "?"],
  ])("monogram for %j is %j", (title, initials) => {
    const { q } = mountPanel("panel", { title });
    expect(q<HTMLElement>(".scb-avatar-lg").dataset.initials).toBe(initials);
  });

  it("uses the logo for both avatars when there is one", () => {
    const { q, panel } = mountPanel("panel", { title: "Acme", logo_url: "/media/b_test/logo" });
    panel.addMessage("bot", "hi");
    expect(q(".scb-avatar-lg img.scb-logo")).not.toBeNull();
    expect(q(".scb-bot .scb-avatar img")?.getAttribute("alt")).toBe("");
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
