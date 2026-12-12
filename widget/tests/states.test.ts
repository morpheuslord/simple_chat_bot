import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ChatApi } from "../src/widget/ChatApi";
import { TurnstileError, TurnstileGate } from "../src/widget/TurnstileGate";
import { ApiError } from "../src/widget/types";
import { installTurnstile, jsonResponse } from "./support";

const NOW = Date.UTC(2026, 11, 12, 16, 0, 0);

async function retryAfter(header: string): Promise<number | null> {
  const fetchFn = vi.fn(async () => jsonResponse({ error: "slow_down", request_id: "r" }, 429, { "Retry-After": header }));
  const client = new ChatApi("", fetchFn as unknown as typeof fetch, () => NOW);
  try {
    await client.chat("k", 1, "x");
  } catch (e) {
    expect(e).toBeInstanceOf(ApiError);
    return (e as ApiError).retryAfter;
  }
  throw new Error("expected a failure");
}

describe("Retry-After", () => {
  it("reads whole seconds", async () => {
    expect(await retryAfter("0")).toBe(0);
    expect(await retryAfter(" 45 ")).toBe(45);
  });

  it("reads an HTTP date as seconds from now, rounded up", async () => {
    expect(await retryAfter(new Date(NOW + 90_500).toUTCString())).toBe(90);
    expect(await retryAfter("Sat, 12 Dec 2026 16:02:00 GMT")).toBe(120);
  });

  it("treats a date in the past as no wait", async () => {
    expect(await retryAfter("Sat, 12 Dec 2026 15:00:00 GMT")).toBe(0);
  });

  it("ignores anything else", async () => {
    for (const bad of ["", "soon", "-5", "1.5", "12abc", "2026-12-12T16:01:00Z", "Sat, 12 Dec 2026 16:02:00 PST", "9".repeat(40)]) {
      expect(await retryAfter(bad)).toBeNull();
    }
  });
});

describe("TurnstileError", () => {
  beforeEach(() => {
    document.head.replaceChildren();
    delete (window as unknown as { turnstile?: unknown }).turnstile;
  });
  afterEach(() => {
    delete (window as unknown as { turnstile?: unknown }).turnstile;
  });

  it("a failed check rejects with reason failed", async () => {
    installTurnstile("fail");
    const p = new TurnstileGate("s", document).solve(document.createElement("div"), "n");
    await expect(p).rejects.toBeInstanceOf(TurnstileError);
    await expect(p).rejects.toMatchObject({ reason: "failed", name: "TurnstileError" });
  });

  it("a script that cannot load rejects with reason unavailable", async () => {
    const p = new TurnstileGate("s", document).solve(document.createElement("div"), "n");
    document.head.querySelector("script")?.onerror?.(new Event("error"));
    await expect(p).rejects.toMatchObject({ reason: "unavailable" });
  });

  it("a script with no api rejects with reason unavailable", async () => {
    const p = new TurnstileGate("s", document).solve(document.createElement("div"), "n");
    document.head.querySelector("script")?.onload?.(new Event("load"));
    await expect(p).rejects.toMatchObject({ reason: "unavailable" });
  });
});
