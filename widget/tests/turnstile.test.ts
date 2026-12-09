import { beforeEach, describe, expect, it, vi } from "vitest";
import { TurnstileGate } from "../src/widget/TurnstileGate";
import { installTurnstile } from "./support";

const URL_EXPECTED = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
const scripts = () => Array.from(document.head.querySelectorAll("script"));

beforeEach(() => {
  document.head.replaceChildren();
  delete (window as unknown as { turnstile?: unknown }).turnstile;
});

describe("TurnstileGate", () => {
  it("loads nothing until a challenge is solved", () => {
    new TurnstileGate("key", document);
    expect(scripts()).toHaveLength(0);
  });

  it("injects the explicit-render script once and renders with action and cData", async () => {
    const gate = new TurnstileGate("site", document);
    const container = document.createElement("div");
    const pending = gate.solve(container, "nonce-9");
    expect(scripts()).toHaveLength(1);
    expect(scripts()[0]?.src).toBe(URL_EXPECTED);
    const fake = installTurnstile("pass");
    scripts()[0]?.onload?.(new Event("load"));
    await expect(pending).resolves.toBe("ts-token");
    expect(fake.calls[0]?.container).toBe(container);
    expect(fake.calls[0]?.options).toMatchObject({ sitekey: "site", action: "chat", cData: "nonce-9" });
    expect(fake.remove).toHaveBeenCalledWith("widget-1");
    await gate.solve(container, "nonce-10");
    expect(scripts()).toHaveLength(1);
  });

  it("skips the script when turnstile is already present", async () => {
    installTurnstile("pass");
    await new TurnstileGate("site", document).solve(document.createElement("div"), "n");
    expect(scripts()).toHaveLength(0);
  });

  it("rejects on an error callback and cleans up", async () => {
    const fake = installTurnstile("fail");
    await expect(new TurnstileGate("s", document).solve(document.createElement("div"), "n")).rejects.toThrow();
    expect(fake.remove).toHaveBeenCalled();
  });

  it("rejects when render throws", async () => {
    (window as unknown as { turnstile: unknown }).turnstile = {
      render: () => {
        throw new Error("bad sitekey");
      },
      remove: vi.fn(),
    };
    await expect(new TurnstileGate("s", document).solve(document.createElement("div"), "n")).rejects.toThrow();
  });

  it("rejects when the script fails to load and retries on the next attempt", async () => {
    const gate = new TurnstileGate("s", document);
    const first = gate.solve(document.createElement("div"), "n");
    scripts()[0]?.onerror?.(new Event("error"));
    await expect(first).rejects.toThrow();
    const second = gate.solve(document.createElement("div"), "n");
    expect(scripts()).toHaveLength(2);
    installTurnstile("pass");
    scripts()[1]?.onload?.(new Event("load"));
    await expect(second).resolves.toBe("ts-token");
  });

  it("rejects when the script loads but defines no api", async () => {
    const gate = new TurnstileGate("s", document);
    const p = gate.solve(document.createElement("div"), "n");
    scripts()[0]?.onload?.(new Event("load"));
    await expect(p).rejects.toThrow();
  });
});
