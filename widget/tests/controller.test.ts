import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { inTime } from "../src/widget/ChatController";
import { TurnstileError, TurnstileGate } from "../src/widget/TurnstileGate";
import { FakeNetwork, FakeServer, type Harness, buildHarness, installTurnstile, jsonResponse, settle } from "./support";

const reply = (text: string, extra: Record<string, unknown> = {}) =>
  jsonResponse({ reply: text, label: "answered", images: [], messages_left: 8, notice: null, ...extra });
const err = (error: string, status: number, headers: Record<string, string> = {}) =>
  jsonResponse({ error, request_id: "r1" }, status, headers);

beforeEach(() => {
  window.sessionStorage.clear();
  document.head.replaceChildren();
});

describe("verification", () => {
  it("shows the greeting and verifies at once in panel mode", async () => {
    const h = buildHarness();
    await settle();
    expect(h.texts()[0]).toBe("Hello there");
    expect(h.server.count("/v1/session/challenge")).toBe(1);
    expect(h.server.calls[0]?.body).toEqual({ ticket: "ticket-1" });
    expect(h.turnstile.calls[0]?.options).toMatchObject({ action: "chat", cData: "nonce-1", sitekey: "site-key" });
    expect(h.server.calls[1]?.body).toEqual({ challenge_id: "c1", turnstile_token: "ts-token" });
    expect(h.session.current()?.session_key).toBe("key-1");
  });

  it("is lazy in bubble mode: nothing happens until the first open", async () => {
    const h = buildHarness({ mode: "bubble" });
    await settle();
    expect(h.server.calls).toHaveLength(0);
    h.host.querySelector<HTMLButtonElement>(".scb-launcher")?.click();
    await settle();
    expect(h.server.count("/v1/session/challenge")).toBe(1);
    expect(h.server.count("/v1/session/verify")).toBe(1);
    h.panel.close();
    h.panel.open();
    await settle();
    expect(h.server.count("/v1/session/challenge")).toBe(1);
  });

  it("reuses a stored session without a new challenge", async () => {
    const first = buildHarness();
    await settle();
    await first.send("one");
    const second = buildHarness({ server: first.server });
    await settle();
    expect(first.server.count("/v1/session/challenge")).toBe(1);
    await second.send("two");
    const chats = first.server.calls.filter((c) => c.path === "/v1/chat");
    expect(chats.map((c) => c.headers["X-Seq"])).toEqual(["1", "2"]);
    expect(chats[1]?.headers.Authorization).toBe("Bearer key-1");
  });

  it("restores earlier messages after navigation", async () => {
    const first = buildHarness();
    await settle();
    await first.send("question");
    const second = buildHarness({ server: first.server });
    expect(second.texts()).toEqual(["Hello there", "question", "Sure."]);
  });

  it("reports a failed Turnstile and allows trying again", async () => {
    const h = buildHarness({ turnstile: "fail" });
    await settle();
    expect(h.texts().at(-1)).toMatch(/could not confirm/i);
    await h.send("hello");
    expect(h.server.count("/v1/chat")).toBe(0);
    expect(h.texts().at(-1)).toMatch(/could not confirm/i);
    expect(h.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(false);
  });

  it("starts a fresh challenge on the next message after a failed check", async () => {
    const h = buildHarness({ turnstile: "fail" });
    await settle();
    expect(h.server.count("/v1/session/challenge")).toBe(1);
    expect(h.session.current()).toBeNull();
    // The visitor's next try gets a working Turnstile and a new challenge.
    const ok = buildHarness({ server: h.server });
    await settle();
    expect(h.server.count("/v1/session/challenge")).toBe(2);
    await ok.send("hello");
    expect(h.server.count("/v1/chat")).toBe(1);
    expect(ok.texts().at(-1)).toBe("Sure.");
  });

  it("retries verification on the same page when the next message is sent", async () => {
    const h = buildHarness({ turnstile: "fail" });
    await settle();
    expect(h.texts().at(-1)).toMatch(/could not confirm/i);
    const before = h.server.count("/v1/session/challenge");
    await h.send("hello");
    expect(h.server.count("/v1/session/challenge")).toBe(before + 1);
    expect(h.turnstile.calls).toHaveLength(before + 1);
    expect(h.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(false);
  });

  it("reloads itself once when the page ticket is stale, then asks for a reload", async () => {
    const server = new FakeServer();
    server.challengeHandler = () => err("reverify", 401);
    const first = buildHarness({ server });
    await settle();
    expect(first.reload).toHaveBeenCalledTimes(1);
    expect(first.texts()).toEqual(["Hello there"]);
    expect(first.host.querySelector(".scb-status")?.textContent).toMatch(/reconnecting/i);
    expect(first.host.querySelector(".scb-busy")).not.toBeNull();
    // The reloaded page is refused too: no second reload, a clear message instead.
    const second = buildHarness({ server });
    await settle();
    expect(second.reload).not.toHaveBeenCalled();
    expect(second.texts().at(-1)).toMatch(/reload/i);
  });

  it("applies blocked from the challenge step", async () => {
    const server = new FakeServer();
    server.challengeHandler = () => err("blocked", 403);
    const h = buildHarness({ server });
    await settle();
    expect(h.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(true);
  });

  it("does not stack challenges when verification is already running", async () => {
    const h = buildHarness({ mode: "bubble" });
    h.panel.open();
    h.panel.close();
    h.panel.open();
    await settle();
    expect(h.server.count("/v1/session/challenge")).toBe(1);
  });
});

describe("long conversations", () => {
  it("each answer keeps the session alive past the first idle window", async () => {
    const h = buildHarness();
    await settle();
    for (let i = 0; i < 4; i += 1) {
      h.clock.now += 500_000;
      await h.send(`q${i}`);
    }
    expect(h.server.count("/v1/session/challenge")).toBe(1);
    const chats = h.server.calls.filter((c) => c.path === "/v1/chat");
    expect(chats.map((c) => c.headers["X-Seq"])).toEqual(["1", "2", "3", "4"]);
    expect(h.session.current()?.expires_at).toBe(h.clock.now + 600_000);
  });

  it("a failed answer does not keep the session alive", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("unavailable", 503));
    h.clock.now += 500_000;
    await h.send("x");
    h.clock.now += 200_000;
    expect(h.session.current()).toBeNull();
  });

  it("an idle visitor is verified again without a reload", async () => {
    const h = buildHarness();
    await settle();
    h.clock.now += 601_000;
    await h.send("back again");
    expect(h.server.count("/v1/session/challenge")).toBe(2);
    expect(h.reload).not.toHaveBeenCalled();
    expect(h.texts().at(-1)).toBe("Sure.");
  });
});

describe("reconnecting after the page ticket expires", () => {
  const expireTicket = async (h: Harness): Promise<void> => {
    h.server.queueChat(() => err("reverify", 401));
    h.server.challengeHandler = () => err("reverify", 401);
    await h.send("two");
  };
  const ticketOk = (server: FakeServer): void => {
    server.challengeHandler = () => jsonResponse({ challenge_id: "c2", nonce: "nonce-2", action: "chat" });
  };

  it("reloads in place, keeps the transcript and sends the waiting message", async () => {
    const first = buildHarness();
    await settle();
    await first.send("one");
    await expireTicket(first);
    expect(first.reload).toHaveBeenCalledTimes(1);
    expect(first.texts().some((t) => /expired|reload/i.test(t))).toBe(false);
    expect(first.host.querySelector(".scb-status")?.textContent).toMatch(/reconnecting/i);

    ticketOk(first.server);
    const second = buildHarness({ server: first.server });
    await settle();
    expect(second.texts()).toEqual(["Hello there", "one", "Sure.", "two", "Sure."]);
    const chats = first.server.calls.filter((c) => c.path === "/v1/chat");
    expect(chats.map((c) => c.body.message)).toEqual(["one", "two", "two"]);
    expect(chats.at(-1)?.headers["X-Seq"]).toBe("1");
    expect(second.reload).not.toHaveBeenCalled();
    expect(second.host.querySelector(".scb-status")?.textContent ?? "").toBe("");
  });

  it("reopens the bubble after the reload", async () => {
    const first = buildHarness({ mode: "bubble" });
    first.panel.open();
    await settle();
    await expireTicket(first);
    ticketOk(first.server);
    const second = buildHarness({ mode: "bubble", server: first.server });
    await settle();
    expect(second.panel.isOpen()).toBe(true);
    expect(second.texts().at(-1)).toBe("Sure.");
  });

  it("a reload while only opening the chat resends nothing", async () => {
    const server = new FakeServer();
    server.challengeHandler = () => err("reverify", 401);
    const first = buildHarness({ server });
    await settle();
    expect(first.reload).toHaveBeenCalledTimes(1);
    ticketOk(server);
    const second = buildHarness({ server });
    await settle();
    expect(server.count("/v1/chat")).toBe(0);
    expect(second.session.current()?.session_key).toBe("key-1");
  });

  it("can reload again later once the new page has verified", async () => {
    const first = buildHarness();
    await settle();
    await expireTicket(first);
    ticketOk(first.server);
    const second = buildHarness({ server: first.server });
    await settle();
    await expireTicket(second);
    expect(second.reload).toHaveBeenCalledTimes(1);
  });

  it("without storage it never reloads and says to reload instead", async () => {
    const h = buildHarness({ storage: null });
    await settle();
    await expireTicket(h);
    expect(h.reload).not.toHaveBeenCalled();
    expect(h.texts().at(-1)).toMatch(/reload/i);
    expect(h.texts().filter((t) => t === "two")).toHaveLength(1);
  });

  it("ignores a garbled reconnect note", async () => {
    window.sessionStorage.setItem("scb:reconnect:b_test", "{nope");
    const h = buildHarness();
    await settle();
    expect(h.server.count("/v1/chat")).toBe(0);
    expect(window.sessionStorage.getItem("scb:reconnect:b_test")).toBeNull();
  });
});

describe("sending", () => {
  it("increments X-Seq and sends bearer auth", async () => {
    const h = buildHarness();
    await settle();
    await h.send("a");
    await h.send("b");
    await h.send("c");
    const chats = h.server.calls.filter((c) => c.path === "/v1/chat");
    expect(chats.map((c) => c.headers["X-Seq"])).toEqual(["1", "2", "3"]);
    expect(chats[0]?.headers.Authorization).toBe("Bearer key-1");
    expect(chats[0]?.body).toEqual({ message: "a" });
    expect(h.session.current()?.seq).toBe(3);
  });

  it("renders the reply, thumbnails and clears the input", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => reply("Here you go", { images: [{ url: "/v1/media/i1?sig=x", caption: "Diagram" }] }));
    h.host.querySelector<HTMLTextAreaElement>("textarea")!.value = "show me";
    await h.send("show me");
    expect(h.texts().at(-1)).toContain("Here you go");
    expect(h.host.querySelector("figcaption")?.textContent).toBe("Diagram");
    expect(h.panel.readInput()).toBe("");
    expect(h.host.querySelector(".scb-typing")).toBeNull();
  });

  it("shows a warning notice and clears it on the next clean reply", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => reply("careful", { notice: "warning" }));
    await h.send("x");
    expect(h.host.querySelector(".scb-warning")?.textContent).toMatch(/misuse/i);
    await h.send("y");
    expect(h.host.querySelector(".scb-warning")?.textContent).toBe("");
  });

  it("ignores empty and whitespace-only input", async () => {
    const h = buildHarness();
    await settle();
    await h.send("");
    await h.send("   \n\t ");
    expect(h.server.count("/v1/chat")).toBe(0);
  });

  it("trims the message before sending", async () => {
    const h = buildHarness();
    await settle();
    await h.send("  hi  ");
    expect(h.server.calls.at(-1)?.body).toEqual({ message: "hi" });
  });

  it("enforces the length limit client-side and keeps the input", async () => {
    const h = buildHarness({ config: { max_message_chars: 10 } });
    await settle();
    h.host.querySelector<HTMLTextAreaElement>("textarea")!.value = "x".repeat(11);
    await h.send("x".repeat(11));
    expect(h.server.count("/v1/chat")).toBe(0);
    expect(h.host.querySelector(".scb-status")?.textContent).toMatch(/10/);
    expect(h.panel.readInput()).toBe("x".repeat(11));
    await h.send("x".repeat(10));
    expect(h.server.count("/v1/chat")).toBe(1);
  });

  it("counts characters, not UTF-16 units", async () => {
    const h = buildHarness({ config: { max_message_chars: 5 } });
    await settle();
    await h.send("😀".repeat(5));
    expect(h.server.count("/v1/chat")).toBe(1);
    await h.send("😀".repeat(6));
    expect(h.server.count("/v1/chat")).toBe(1);
  });

  it("sends unicode and RTL text unchanged", async () => {
    const h = buildHarness();
    await settle();
    await h.send("مرحبا 你好 👩‍💻");
    expect(h.server.calls.at(-1)?.body).toEqual({ message: "مرحبا 你好 👩‍💻" });
  });

  it("drops a second send while one is in flight", async () => {
    const h = buildHarness();
    await settle();
    let release: () => void = () => undefined;
    h.server.queueChat(
      () =>
        new Promise((resolve) => {
          release = () => resolve(reply("done"));
        }),
    );
    const first = h.send("one");
    await settle();
    await h.send("two");
    release();
    await first;
    expect(h.server.count("/v1/chat")).toBe(1);
  });

  it("renders hostile and huge replies safely", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => reply('<img src=x onerror=alert(1)><script>alert(1)</script>'));
    await h.send("a");
    h.server.queueChat(() => reply("z".repeat(3_000_000)));
    await h.send("b");
    h.server.queueChat(() => reply(""));
    await h.send("c");
    expect(h.host.querySelector("script")).toBeNull();
    expect(h.host.querySelector(".scb-bot img")).toBeNull();
    expect(h.texts().some((t) => t.includes("<script>"))).toBe(true);
  });

  it("renders hostile captions and urls from the server safely", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() =>
      reply("pics", {
        images: [
          { url: "javascript:alert(1)", caption: "x" },
          { url: "/v1/media/i?sig=s", caption: '"><img src=x onerror=alert(1)>' },
        ],
      }),
    );
    await h.send("a");
    expect(h.host.querySelectorAll(".scb-images img")).toHaveLength(1);
    expect(h.host.querySelector("[onerror]")).toBeNull();
  });
});

describe("error codes", () => {
  it("reverify: re-verifies silently once and retries the message", async () => {
    const h = buildHarness();
    await settle();
    await h.send("first");
    h.server.queueChat(() => err("reverify", 401), () => reply("after retry"));
    await h.send("second");
    expect(h.server.count("/v1/session/challenge")).toBe(2);
    const chats = h.server.calls.filter((c) => c.path === "/v1/chat");
    expect(chats).toHaveLength(3);
    expect(chats[1]?.headers.Authorization).toBe("Bearer key-1");
    expect(chats[1]?.headers["X-Seq"]).toBe("2");
    expect(chats[2]?.headers.Authorization).toBe("Bearer key-2");
    expect(chats[2]?.headers["X-Seq"]).toBe("1");
    expect(chats[2]?.body).toEqual({ message: "second" });
    expect(h.texts().at(-1)).toContain("after retry");
    expect(h.texts().filter((t) => t === "second")).toHaveLength(1);
  });

  it("reverify twice: gives up with a friendly message and no loop", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("reverify", 401), () => err("reverify", 401));
    await h.send("x");
    expect(h.server.count("/v1/chat")).toBe(2);
    expect(h.texts().at(-1)).toMatch(/expired/i);
    expect(h.session.current()).toBeNull();
  });

  it("re-verifies before sending when the message budget is used up", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => reply("last one", { messages_left: 0 }));
    await h.send("a");
    await h.send("b");
    expect(h.server.count("/v1/session/challenge")).toBe(2);
    const chats = h.server.calls.filter((c) => c.path === "/v1/chat");
    expect(chats.map((c) => c.headers["X-Seq"])).toEqual(["1", "1"]);
  });

  it("slow_down: shows the wait, blocks sending, then unlocks", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("slow_down", 429, { "Retry-After": "7" }));
    await h.send("a");
    expect(h.texts().at(-1)).toContain("7 seconds");
    // Typing does not unlock Send while the wait runs.
    const input = h.host.querySelector<HTMLTextAreaElement>("textarea")!;
    input.value = "b";
    input.dispatchEvent(new Event("input"));
    expect(h.host.querySelector<HTMLButtonElement>(".scb-send")?.disabled).toBe(true);
    await h.send("b");
    expect(h.server.count("/v1/chat")).toBe(1);
    h.timers.forEach((t) => t());
    expect(h.host.querySelector<HTMLButtonElement>(".scb-send")?.disabled).toBe(false);
    await h.send("c");
    expect(h.server.count("/v1/chat")).toBe(2);
  });

  it("slow_down: defaults and clamps the wait", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("slow_down", 429));
    await h.send("a");
    expect(h.texts().at(-1)).toContain("30 seconds");
    h.timers.forEach((t) => t());
    h.server.queueChat(() => err("slow_down", 429, { "Retry-After": "999999" }));
    await h.send("b");
    expect(h.texts().at(-1)).toContain("in about 5 minutes");
    h.timers.forEach((t) => t());
    h.server.queueChat(() => err("slow_down", 429, { "Retry-After": "0" }));
    await h.send("c");
    expect(h.texts().at(-1)).toContain("in 1 second.");
  });

  it("blocked: friendly message and input disabled for good", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("blocked", 403));
    await h.send("a");
    expect(h.texts().at(-1)).toBe("Chat is paused for this connection. You can try again later.");
    expect(h.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(true);
    expect(h.host.querySelector<HTMLButtonElement>(".scb-send")?.disabled).toBe(true);
  });

  it("unavailable: friendly message, input stays usable", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("unavailable", 503));
    await h.send("a");
    expect(h.texts().at(-1)).toMatch(/unavailable/i);
    expect(h.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(false);
    await h.send("b");
    expect(h.server.count("/v1/chat")).toBe(2);
  });

  it("bad_request: asks to rephrase", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("bad_request", 400));
    await h.send("a");
    expect(h.texts().at(-1)).toMatch(/rephrase/i);
  });

  it("garbage responses read as unavailable", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => new Response("<html>oops</html>", { status: 502 }));
    await h.send("a");
    expect(h.texts().at(-1)).toMatch(/unavailable/i);
    h.server.queueChat(() => new Response("<html>oops</html>", { status: 502 }));
    await h.send("b");
    expect(h.texts().at(-1)).toMatch(/unavailable/i);
    h.server.queueChat(() => jsonResponse({ surprise: true }));
    await h.send("c");
    expect(h.texts().at(-1)).toMatch(/unavailable/i);
  });
});

describe("accessibility and keyboard", () => {
  it("has a live log, labelled dialog and labelled input", async () => {
    const h = buildHarness();
    await settle();
    expect(h.host.querySelector(".scb-log")?.getAttribute("role")).toBe("log");
    expect(h.host.querySelector(".scb-log")?.getAttribute("aria-live")).toBe("polite");
    expect(h.host.querySelector("[role=dialog]")?.getAttribute("aria-label")).toBe("Acme Bot");
    expect(h.host.querySelector("textarea")?.getAttribute("aria-label")).toBeTruthy();
  });

  it("bubble: open focuses the input, Escape closes and refocuses the launcher", async () => {
    const h = buildHarness({ mode: "bubble" });
    const launcher = h.host.querySelector<HTMLButtonElement>(".scb-launcher")!;
    expect(h.host.querySelector<HTMLElement>(".scb-panel")?.hidden).toBe(true);
    expect(launcher.getAttribute("aria-expanded")).toBe("false");
    launcher.click();
    expect(launcher.getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(h.host.querySelector("textarea"));
    // jsdom has matchMedia (no reduced motion), so the panel folds away first.
    vi.useFakeTimers();
    try {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
      expect(launcher.getAttribute("aria-expanded")).toBe("false");
      expect(document.activeElement).toBe(launcher);
      vi.runOnlyPendingTimers();
      expect(h.host.querySelector<HTMLElement>(".scb-panel")?.hidden).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("Enter sends, Shift+Enter does not", async () => {
    const h = buildHarness();
    await settle();
    const input = h.host.querySelector<HTMLTextAreaElement>("textarea")!;
    input.value = "hello";
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", shiftKey: true, bubbles: true, cancelable: true }));
    await settle();
    expect(h.server.count("/v1/chat")).toBe(0);
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await settle();
    expect(h.server.count("/v1/chat")).toBe(1);
  });

  it("panel mode has no close button and ignores Escape", async () => {
    const h = buildHarness();
    await settle();
    expect(h.host.querySelector(".scb-close")).toBeNull();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(h.host.querySelector<HTMLElement>(".scb-panel")?.hidden).toBe(false);
  });

  it("enlarges an image and Escape closes only the lightbox first", async () => {
    const h = buildHarness({ mode: "bubble" });
    h.panel.open();
    await settle();
    h.server.queueChat(() => reply("pic", { images: [{ url: "/v1/media/i?sig=s", caption: "Cap" }] }));
    await h.send("x");
    h.host.querySelector<HTMLButtonElement>(".scb-thumb")?.click();
    expect(h.host.querySelector(".scb-lightbox img")).not.toBeNull();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(h.host.querySelector(".scb-lightbox")).toBeNull();
    expect(h.host.querySelector<HTMLElement>(".scb-panel")?.hidden).toBe(false);
    vi.useFakeTimers();
    try {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
      vi.runOnlyPendingTimers();
      expect(h.host.querySelector<HTMLElement>(".scb-panel")?.hidden).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("starter questions", () => {
  const look = { title: "Acme Bot", starter_questions: ["What does it cost?", "Is there a trial?"] };
  const chips = (h: Harness) => Array.from(h.host.querySelectorAll<HTMLButtonElement>(".scb-starter"));

  it("are offered under the greeting and sent like a typed message", async () => {
    const h = buildHarness({ config: { look } });
    await settle();
    expect(chips(h).map((c) => c.textContent)).toEqual(look.starter_questions);
    chips(h)[1]?.click();
    await settle();
    const chat = h.server.calls.find((c) => c.path === "/v1/chat");
    expect(chat?.body).toEqual({ message: "Is there a trial?" });
    expect(chat?.headers.Authorization).toBe("Bearer key-1");
    expect(h.texts()).toEqual(["Hello there", "Is there a trial?", "Sure."]);
    expect(chips(h)).toHaveLength(0);
  });

  it("go through the same gates: nothing is sent while a message is in flight", async () => {
    const h = buildHarness({ config: { look } });
    await settle();
    const stale = chips(h)[0];
    let release: () => void = () => undefined;
    h.server.queueChat(() => new Promise((resolve) => (release = () => resolve(reply("ok")))));
    void h.send("typed first");
    await settle();
    // The typed message removed them; a stale reference still cannot send.
    expect(chips(h)).toHaveLength(0);
    stale?.click();
    release();
    await settle();
    expect(h.server.count("/v1/chat")).toBe(1);
    expect(h.texts()).toEqual(["Hello there", "typed first", "ok"]);
  });

  it("a server refusal still applies to a starter question", async () => {
    const h = buildHarness({ config: { look } });
    await settle();
    h.server.queueChat(() => err("blocked", 403));
    chips(h)[0]?.click();
    await settle();
    expect(h.texts().at(-1)).toBe("Chat is paused for this connection. You can try again later.");
    expect(h.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(true);
  });

  it("are not offered again once the visitor has asked something", async () => {
    const first = buildHarness({ config: { look } });
    await settle();
    await first.send("question");
    const second = buildHarness({ server: first.server, config: { look } });
    expect(second.host.querySelector(".scb-starters")).toBeNull();
  });

  it("are offered again on a later page if the visitor never asked", async () => {
    buildHarness({ config: { look } });
    await settle();
    const next = buildHarness({ config: { look } });
    expect(chips(next)).toHaveLength(2);
  });
});

describe("teaser", () => {
  const look = { title: "Acme Bot", launcher: { teaser: "Need a hand?", teaser_delay_s: 2 } };

  afterEach(() => {
    vi.useRealTimers();
  });

  it("is scheduled for a new visitor in bubble mode", () => {
    vi.useFakeTimers();
    const h = buildHarness({ mode: "bubble", config: { look } });
    vi.advanceTimersByTime(2000);
    expect(h.host.querySelector(".scb-teaser-text")?.textContent).toBe("Need a hand?");
  });

  it("a dismissal holds for the rest of the visit", () => {
    vi.useFakeTimers();
    const h = buildHarness({ mode: "bubble", config: { look } });
    vi.advanceTimersByTime(2000);
    h.host.querySelector<HTMLButtonElement>(".scb-teaser-close")?.click();
    expect(h.session.teaserSeen()).toBe(true);
    const next = buildHarness({ mode: "bubble", config: { look } });
    vi.advanceTimersByTime(10_000);
    expect(next.host.querySelector(".scb-teaser")).toBeNull();
  });

  it("opening the chat counts as seeing it", () => {
    vi.useFakeTimers();
    const h = buildHarness({ mode: "bubble", config: { look } });
    h.host.querySelector<HTMLButtonElement>(".scb-launcher")?.click();
    expect(h.session.teaserSeen()).toBe(true);
    vi.advanceTimersByTime(10_000);
    expect(h.host.querySelector(".scb-teaser")).toBeNull();
  });

  it("still works without storage, for this page only", () => {
    vi.useFakeTimers();
    const h = buildHarness({ mode: "bubble", config: { look }, storage: null });
    vi.advanceTimersByTime(2000);
    h.host.querySelector<HTMLButtonElement>(".scb-teaser-close")?.click();
    expect(h.host.querySelector(".scb-teaser")).toBeNull();
    expect(h.session.teaserSeen()).toBe(false);
  });
});

describe("graceful states", () => {
  const notices = (h: Harness) => Array.from(h.host.querySelectorAll<HTMLElement>(".scb-notice"));
  const action = (h: Harness) => h.host.querySelector<HTMLButtonElement>(".scb-notice-action");
  const userTurns = (h: Harness, text: string) =>
    Array.from(h.host.querySelectorAll(".scb-user")).filter((m) => m.textContent === text).length;

  it("a slow reply gets a calm line after 8 seconds, gone once the answer arrives", async () => {
    const h = buildHarness();
    await settle();
    let release: () => void = () => undefined;
    h.server.queueChat(() => new Promise((resolve) => (release = () => resolve(reply("finally")))));
    const sent = h.send("big question");
    await settle();
    expect(h.delays).toContain(8000);
    expect(h.host.querySelector(".scb-slow")).toBeNull();
    h.fire(8000);
    expect(h.host.querySelector(".scb-slow")?.textContent).toMatch(/longer than usual/i);
    expect(h.host.querySelector(".scb-typing")).not.toBeNull();
    release();
    await sent;
    expect(h.host.querySelector(".scb-slow")).toBeNull();
    expect(h.texts().at(-1)).toBe("finally");
  });

  it("a fast reply never shows the slow line, even if its timer fires late", async () => {
    const h = buildHarness();
    await settle();
    await h.send("quick");
    h.fire(8000);
    expect(h.host.querySelector(".scb-slow")).toBeNull();
  });

  it("provider failure: says so, and Try again resends the same message once", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("unavailable", 503));
    await h.send("pricing?");
    expect(notices(h)).toHaveLength(1);
    expect(h.texts().at(-1)).toMatch(/unavailable right now/i);
    expect(action(h)?.textContent).toBe("Try again");
    action(h)?.click();
    await settle();
    const chats = h.server.calls.filter((c) => c.path === "/v1/chat");
    expect(chats.map((c) => c.body.message)).toEqual(["pricing?", "pricing?"]);
    expect(userTurns(h, "pricing?")).toBe(1);
    expect(notices(h)).toHaveLength(0);
    expect(h.texts().at(-1)).toBe("Sure.");
  });

  it("server unreachable: queues the message and sends it again by itself", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => Promise.reject(new TypeError("Failed to fetch")));
    await h.send("are you there?");
    expect(h.texts().at(-1)).toMatch(/could not reach the assistant\. Trying again in 5 seconds/i);
    expect(action(h)?.textContent).toBe("Try now");
    // While it waits, nothing else can be sent.
    expect(h.host.querySelector<HTMLButtonElement>(".scb-send")?.disabled).toBe(true);
    await h.send("another");
    expect(h.server.count("/v1/chat")).toBe(1);
    h.fire(5000);
    await settle();
    expect(h.server.count("/v1/chat")).toBe(2);
    expect(h.server.calls.at(-1)?.body).toEqual({ message: "are you there?" });
    expect(userTurns(h, "are you there?")).toBe(1);
    expect(notices(h)).toHaveLength(0);
    expect(h.texts().at(-1)).toBe("Sure.");
  });

  it("waits longer after each failed try", async () => {
    const h = buildHarness();
    await settle();
    const down = () => Promise.reject(new TypeError("Failed to fetch"));
    h.server.queueChat(down, down);
    await h.send("hello?");
    h.fire(5000);
    await settle();
    expect(h.texts().at(-1)).toMatch(/in 10 seconds/);
    expect(notices(h)).toHaveLength(1);
  });

  it("offline: holds the message without trying, then sends it when the connection is back", async () => {
    const h = buildHarness();
    await settle();
    h.net.up = false;
    await h.send("still there?");
    expect(h.server.count("/v1/chat")).toBe(0);
    expect(h.texts().at(-1)).toMatch(/you are offline/i);
    h.net.restore();
    await settle();
    expect(h.server.count("/v1/chat")).toBe(1);
    expect(h.texts().at(-1)).toBe("Sure.");
    // The retry timer it had set does nothing now.
    h.fire(5000);
    await settle();
    expect(h.server.count("/v1/chat")).toBe(1);
  });

  it("offline: Try now sends at once", async () => {
    const h = buildHarness();
    await settle();
    h.net.up = false;
    await h.send("hi");
    h.net.up = true;
    action(h)?.click();
    await settle();
    expect(h.server.count("/v1/chat")).toBe(1);
    expect(h.cleared.size).toBeGreaterThan(0);
    expect(h.texts().at(-1)).toBe("Sure.");
  });

  it("offline before verifying: says so and connects when the connection is back", async () => {
    const net = new FakeNetwork();
    net.up = false;
    const h = buildHarness({ net });
    await settle();
    expect(h.server.count("/v1/session/challenge")).toBe(0);
    expect(h.texts().at(-1)).toMatch(/offline/i);
    net.restore();
    await settle();
    expect(h.server.count("/v1/session/challenge")).toBe(1);
    expect(notices(h)).toHaveLength(0);
  });

  it("Turnstile failure: Try again runs the check again and sends the waiting message", async () => {
    const h = buildHarness({ turnstile: "fail" });
    await settle();
    expect(action(h)?.textContent).toBe("Try again");
    await h.send("hello");
    expect(h.texts().at(-1)).toMatch(/could not confirm you are human/i);
    expect(notices(h)).toHaveLength(1);
    installTurnstile("pass");
    action(h)?.click();
    await settle();
    expect(h.server.calls.find((c) => c.path === "/v1/chat")?.body).toEqual({ message: "hello" });
    expect(userTurns(h, "hello")).toBe(1);
    expect(h.texts().at(-1)).toBe("Sure.");
  });

  it("session expired: renews quietly and retries once, with no notice", async () => {
    const h = buildHarness();
    await settle();
    await h.send("first");
    const statuses: string[] = [];
    const status = h.host.querySelector(".scb-status")!;
    new MutationObserver(() => statuses.push(status.textContent ?? "")).observe(status, {
      childList: true,
      characterData: true,
      subtree: true,
    });
    h.server.queueChat(() => err("reverify", 401), () => reply("renewed"));
    await h.send("second");
    await settle();
    expect(h.server.count("/v1/session/challenge")).toBe(2);
    expect(h.texts().at(-1)).toBe("renewed");
    expect(statuses.some((t) => /checking/i.test(t))).toBe(false);
    expect(h.texts().some((t) => /expired/i.test(t))).toBe(false);
  });

  it("rate limited: tells the visitor when the next message can go", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("slow_down", 429, { "Retry-After": "45" }));
    await h.send("a");
    expect(h.texts().at(-1)).toBe(
      "You are sending messages faster than this chat allows. You can send again in 45 seconds.",
    );
  });

  it("provider failure inside a reply: shown as a notice, not an answer, and Try again resends", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() =>
      jsonResponse({ reply: "Our assistant is resting.", label: "unavailable", images: [], messages_left: 8, notice: null }),
    );
    await h.send("opening hours?");
    expect(notices(h)).toHaveLength(1);
    expect(notices(h)[0]?.textContent).toContain("Our assistant is resting.");
    expect(h.host.querySelectorAll(".scb-bot:not(.scb-notice):not(.scb-typing)")).toHaveLength(1);
    expect(h.session.loadTranscript().map((e) => e.role)).toEqual(["user"]);
    expect(action(h)?.textContent).toBe("Try again");
    action(h)?.click();
    await settle();
    const chats = h.server.calls.filter((c) => c.path === "/v1/chat");
    expect(chats.map((c) => c.body.message)).toEqual(["opening hours?", "opening hours?"]);
    expect(userTurns(h, "opening hours?")).toBe(1);
    expect(notices(h)).toHaveLength(0);
    expect(h.texts().at(-1)).toBe("Sure.");
  });

  it("provider failure with an empty reply falls back to the widget's own line", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => jsonResponse({ reply: " ", label: "unavailable", images: [], messages_left: 8 }));
    await h.send("hi");
    expect(notices(h)[0]?.textContent).toMatch(/unavailable right now\. Your message was not lost\./);
  });

  it("session expired twice: offers Try again, which renews and sends the same message", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("reverify", 401), () => err("reverify", 401));
    await h.send("x");
    expect(notices(h)).toHaveLength(1);
    expect(notices(h)[0]?.textContent).toMatch(/expired and could not be renewed/i);
    action(h)?.click();
    await settle();
    expect(h.server.count("/v1/session/challenge")).toBe(3);
    expect(h.server.calls.at(-1)?.body).toEqual({ message: "x" });
    expect(userTurns(h, "x")).toBe(1);
    expect(h.texts().at(-1)).toBe("Sure.");
  });

  it("rate limited: once the wait is over, Send again resends the refused message", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("slow_down", 429, { "Retry-After": "12" }));
    await h.send("menu?");
    expect(h.delays).toContain(12_000);
    expect(notices(h)).toHaveLength(0);
    h.fire(12_000);
    expect(notices(h)[0]?.textContent).toContain("You can send messages again.");
    expect(action(h)?.textContent).toBe("Send again");
    action(h)?.click();
    await settle();
    expect(h.server.calls.filter((c) => c.path === "/v1/chat").map((c) => c.body.message)).toEqual(["menu?", "menu?"]);
    expect(userTurns(h, "menu?")).toBe(1);
    expect(h.texts().at(-1)).toBe("Sure.");
  });

  it("rate limited by an HTTP date: counts down from the date", async () => {
    const h = buildHarness();
    await settle();
    const at = new Date(Date.now() + 61_000).toUTCString();
    h.server.queueChat(() => err("slow_down", 429, { "Retry-After": at }));
    await h.send("a");
    expect(h.texts().at(-1)).toMatch(/You can send again in (60|61) seconds\./);
  });

  it("Turnstile script blocked: explains it and Try again runs the check again", async () => {
    const solve = vi.spyOn(TurnstileGate.prototype, "solve");
    solve.mockRejectedValueOnce(new TurnstileError("unavailable"));
    const h = buildHarness();
    await settle();
    expect(notices(h)[0]?.textContent).toMatch(/human check could not load/i);
    solve.mockRestore();
    action(h)?.click();
    await settle();
    expect(h.session.current()).not.toBeNull();
    expect(notices(h)).toHaveLength(0);
  });

  it("unknown error: generic message, the message is kept and Try again resends it", async () => {
    const h = buildHarness();
    await settle();
    const seq = vi.spyOn(h.session, "nextSeq").mockImplementationOnce(() => {
      throw new Error("boom");
    });
    await h.send("still here?");
    expect(notices(h)[0]?.querySelector(".scb-notice-text")?.textContent).toBe(
      "Something went wrong on our side. Your message was not lost.",
    );
    expect(notices(h)[0]?.textContent).not.toMatch(/human/i);
    seq.mockRestore();
    action(h)?.click();
    await settle();
    expect(h.server.calls.filter((c) => c.path === "/v1/chat").map((c) => c.body.message)).toEqual(["still here?"]);
    expect(userTurns(h, "still here?")).toBe(1);
    expect(h.texts().at(-1)).toBe("Sure.");
  });

  it("states are announced: the log is polite-live and the slow line is a status", async () => {
    const h = buildHarness();
    await settle();
    expect(h.host.querySelector(".scb-log")?.getAttribute("aria-live")).toBe("polite");
    h.server.queueChat(() => new Promise<Response>(() => undefined));
    void h.send("q");
    await settle();
    h.fire(8000);
    expect(h.host.querySelector(".scb-slow")?.getAttribute("role")).toBe("status");
    expect(h.host.querySelector(".scb-log .scb-slow")).not.toBeNull();
  });

  it("blocked for a while: says when to come back", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => err("blocked", 403, { "Retry-After": "7200" }));
    await h.send("a");
    expect(h.texts().at(-1)).toMatch(/try again in about 2 hours/i);
    expect(h.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(true);
  });
});

describe("inTime", () => {
  it.each([
    [0, "in 1 second"],
    [1, "in 1 second"],
    [45, "in 45 seconds"],
    [89, "in 89 seconds"],
    [90, "in about 2 minutes"],
    [300, "in about 5 minutes"],
    [3600, "in about 60 minutes"],
    [5400, "in about 2 hours"],
    [3 * 86400, "in about 72 hours"],
  ])("%i seconds reads %j", (seconds, text) => {
    expect(inTime(seconds)).toBe(text);
  });
});
