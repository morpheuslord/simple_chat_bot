import { beforeEach, describe, expect, it, vi } from "vitest";
import { ChatApi } from "../src/widget/ChatApi";
import { waitText } from "../src/widget/ChatController";
import { ApiError } from "../src/widget/types";
import { FakeServer, buildHarness, jsonResponse, settle } from "./support";

const banned = (body: Record<string, unknown> = {}, headers: Record<string, string> = {}) =>
  jsonResponse({ error: "blocked", request_id: "r1", ...body }, 403, headers);

beforeEach(() => {
  window.sessionStorage.clear();
  document.head.replaceChildren();
});

async function failure(response: Response): Promise<ApiError> {
  const fn = vi.fn(async () => response);
  try {
    await new ChatApi("", fn as unknown as typeof fetch).chat("k", 1, "x");
  } catch (e) {
    expect(e).toBeInstanceOf(ApiError);
    return e as ApiError;
  }
  throw new Error("expected a failure");
}

describe("ChatApi reads a ban", () => {
  it("takes the reference and retry_after_s from the body", async () => {
    const err = await failure(banned({ reference: "B-1A2B3C4D", retry_after_s: 7200 }));
    expect(err.code).toBe("blocked");
    expect(err.reference).toBe("B-1A2B3C4D");
    expect(err.retryAfter).toBe(7200);
  });

  it("prefers the body's wait and falls back to Retry-After", async () => {
    expect((await failure(banned({ retry_after_s: 60 }, { "Retry-After": "999" }))).retryAfter).toBe(60);
    expect((await failure(banned({ retry_after_s: null }, { "Retry-After": "120" }))).retryAfter).toBe(120);
    expect((await failure(banned({ retry_after_s: "soon" }, { "Retry-After": "30" }))).retryAfter).toBe(30);
    expect((await failure(banned({ retry_after_s: -5 }))).retryAfter).toBeNull();
    expect((await failure(banned({ retry_after_s: 12.2 }))).retryAfter).toBe(13);
  });

  it("an open-ended ban has no wait", async () => {
    const err = await failure(banned({ reference: "B-00FF00AA", retry_after_s: null }));
    expect(err.retryAfter).toBeNull();
    expect(err.reference).toBe("B-00FF00AA");
  });

  it("works without a reference and drops odd ones", async () => {
    expect((await failure(banned())).reference).toBeNull();
    for (const bad of [5, "", "   ", "<b>x</b>", "B 1A2B", "-B1", "x".repeat(41), null, ["B-1"]]) {
      expect((await failure(banned({ reference: bad }))).reference).toBeNull();
    }
    expect((await failure(banned({ reference: "  B-1A2B3C4D " }))).reference).toBe("B-1A2B3C4D");
  });

  it("reads an error of banned, or a bare 403, as blocked", async () => {
    expect((await failure(jsonResponse({ error: "banned", reference: "B-12345678" }, 403))).code).toBe("blocked");
    const bare = await failure(new Response("", { status: 403 }));
    expect(bare.code).toBe("blocked");
    expect(bare.reference).toBeNull();
  });

  it("keeps a reference only on a blocked answer", async () => {
    const err = await failure(jsonResponse({ error: "slow_down", reference: "B-1A2B3C4D" }, 429));
    expect(err.reference).toBeNull();
  });
});

describe("waitText", () => {
  it.each([
    [0, "in 1 second"],
    [45, "in 45 seconds"],
    [300, "in about 5 minutes"],
    [3599, "in about 60 minutes"],
    [3600, "in about an hour"],
    [5399, "in about an hour"],
    [5400, "in about 2 hours"],
    [3 * 3600 + 600, "in about 3 hours"],
    [35 * 3600, "in about 35 hours"],
    [36 * 3600, "in about 2 days"],
    [3 * 86400, "in about 3 days"],
  ])("%i seconds reads %j", (seconds, text) => {
    expect(waitText(seconds)).toBe(text);
  });
});

describe("paused chat notice", () => {
  const notice = (h: ReturnType<typeof buildHarness>) => h.host.querySelector<HTMLElement>(".scb-paused");

  it("says chat is paused, when to come back, and the reference", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => banned({ reference: "B-1A2B3C4D", retry_after_s: 7200 }, { "Retry-After": "7200" }));
    await h.send("a");
    const box = notice(h);
    expect(box).not.toBeNull();
    expect(box?.dataset.tone).toBe("warn");
    expect(box?.querySelector(".scb-notice-text")?.textContent).toBe(
      "Chat is paused for this connection. You can try again in about 2 hours.",
    );
    expect(box?.querySelector(".scb-ref-line")?.textContent).toBe(
      "If you think this is a mistake, contact the site owner and quote this reference: B-1A2B3C4D",
    );
    expect(box?.querySelector("code.scb-ref")?.textContent).toBe("B-1A2B3C4D");
    // It sits in the polite live log, so screen readers hear it like other notices.
    const log = box?.closest(".scb-log");
    expect(log?.getAttribute("role")).toBe("log");
    expect(log?.getAttribute("aria-live")).toBe("polite");
    expect(h.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(true);
    expect(h.host.querySelector<HTMLButtonElement>(".scb-send")?.disabled).toBe(true);
  });

  it("says later for an open-ended pause and leaves out a missing reference", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => banned({ retry_after_s: null }));
    await h.send("a");
    const box = notice(h);
    expect(box?.textContent).toBe("Chat is paused for this connection. You can try again later.");
    expect(box?.querySelector(".scb-ref-line")).toBeNull();
    expect(box?.querySelector("button")).toBeNull();
  });

  it("shows days for a long pause", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => banned({ reference: "B-AAAA0000", retry_after_s: 3 * 86400 }));
    await h.send("a");
    expect(notice(h)?.querySelector(".scb-notice-text")?.textContent).toMatch(/try again in about 3 days\.$/);
  });

  it("is shown when the challenge step is refused too", async () => {
    const server = new FakeServer();
    server.challengeHandler = () => banned({ reference: "B-0BADC0DE" });
    const h = buildHarness({ server });
    await settle();
    expect(notice(h)?.querySelector("code.scb-ref")?.textContent).toBe("B-0BADC0DE");
    expect(h.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(true);
  });

  it("is said once: reopening a paused chat does not ask the server again", async () => {
    const server = new FakeServer();
    server.challengeHandler = () => banned({ reference: "B-0BADC0DE", retry_after_s: 600 });
    const h = buildHarness({ server, mode: "bubble" });
    h.panel.open();
    await settle();
    expect(server.count("/v1/session/challenge")).toBe(1);
    h.panel.close();
    h.panel.open();
    h.net.restore();
    await settle();
    await h.send("still there?");
    expect(server.count("/v1/session/challenge")).toBe(1);
    expect(h.host.querySelectorAll(".scb-paused")).toHaveLength(1);
    expect(h.texts().some((t) => t.includes("still there?"))).toBe(false);
  });

  it("lifts by itself once a timed pause is over", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => banned({ reference: "B-1A2B3C4D", retry_after_s: 1200 }));
    await h.send("a");
    const input = h.host.querySelector<HTMLTextAreaElement>("textarea");
    expect(input?.disabled).toBe(true);
    h.fire(1200 * 1000);
    expect(input?.disabled).toBe(false);
    expect(h.texts().at(-1)).toBe("You can send messages again.");
    // The paused notice stays as a record of what happened.
    expect(notice(h)).not.toBeNull();
    await h.send("b");
    expect(h.texts().at(-1)).toBe("Sure.");
  });

  it("stays paused until a reload when the pause has no set end or a very long one", async () => {
    for (const wait of [null, 30 * 86400]) {
      const h = buildHarness();
      await settle();
      h.server.queueChat(() => banned({ retry_after_s: wait }));
      const before = h.delays.length;
      await h.send("a");
      expect(h.delays.slice(before).filter((ms) => ms >= 1000 * 3600)).toEqual([]);
      expect(h.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(true);
    }
  });

  it("puts the reference in as text, never as markup", async () => {
    const h = buildHarness();
    await settle();
    h.server.queueChat(() => banned({ reference: "B-1<img src=x>" }));
    await h.send("a");
    expect(notice(h)?.querySelector("img")).toBeNull();
    expect(notice(h)?.querySelector(".scb-ref")).toBeNull();
  });
});
