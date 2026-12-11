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

  describe("recovery", () => {
    type Opts = Record<string, (...args: unknown[]) => unknown>;
    const manual = () => {
      let options: Opts = {};
      const remove = vi.fn();
      const render = vi.fn((_c: HTMLElement, o: unknown) => {
        options = o as Opts;
        return "w1";
      });
      (window as unknown as { turnstile: unknown }).turnstile = { render, remove };
      return { render, remove, opts: () => options };
    };
    const start = (deadline?: number) => {
      const fake = manual();
      const gate = new TurnstileGate("s", document, undefined, deadline);
      const p = gate.solve(document.createElement("div"), "n");
      const settled = vi.fn();
      p.then(
        () => settled("ok"),
        () => settled("rejected"),
      );
      return { fake, p, settled };
    };
    const tick = async () => {
      for (let i = 0; i < 10; i += 1) await Promise.resolve();
    };

    it("passes Turnstile's own retry and refresh options", async () => {
      const { fake } = start();
      await tick();
      expect(fake.opts()).toMatchObject({
        sitekey: "s",
        action: "chat",
        cData: "n",
        theme: "auto",
        retry: "auto",
        "retry-interval": 8000,
        "refresh-expired": "auto",
        "refresh-timeout": "auto",
      });
    });

    it("does not reject on expiry or timeout and still takes a later token", async () => {
      const { fake, p, settled } = start();
      await tick();
      fake.opts()["expired-callback"]?.();
      fake.opts()["timeout-callback"]?.();
      await tick();
      expect(settled).not.toHaveBeenCalled();
      expect(fake.remove).not.toHaveBeenCalled();
      fake.opts().callback?.("late-token");
      await expect(p).resolves.toBe("late-token");
      expect(fake.remove).toHaveBeenCalledTimes(1);
    });

    it("tolerates errors under the limit and rejects at the limit", async () => {
      const { fake, p, settled } = start();
      await tick();
      expect(fake.opts()["error-callback"]?.("300010")).toBe(true);
      expect(fake.opts()["error-callback"]?.("110600")).toBe(true);
      await tick();
      expect(settled).not.toHaveBeenCalled();
      fake.opts()["error-callback"]?.("300010");
      await expect(p).rejects.toThrow();
      expect(fake.remove).toHaveBeenCalledTimes(1);
    });

    it("rejects at once on a config error that can never succeed", async () => {
      const { fake, p } = start();
      await tick();
      fake.opts()["error-callback"]?.("110200");
      await expect(p).rejects.toThrow();
      expect(fake.remove).toHaveBeenCalledTimes(1);
    });

    it("rejects and removes the widget when the deadline runs out", async () => {
      vi.useFakeTimers();
      try {
        const { fake, settled } = start(5000);
        await vi.advanceTimersByTimeAsync(4999);
        expect(settled).not.toHaveBeenCalled();
        await vi.advanceTimersByTimeAsync(2);
        expect(settled).toHaveBeenCalledWith("rejected");
        expect(fake.remove).toHaveBeenCalledTimes(1);
        // Late callbacks change nothing.
        fake.opts().callback?.("too-late");
        fake.opts()["error-callback"]?.("110200");
        expect(fake.remove).toHaveBeenCalledTimes(1);
      } finally {
        vi.useRealTimers();
      }
    });

    it("removes the widget exactly once and stops the deadline after a token", async () => {
      vi.useFakeTimers();
      try {
        const { fake, settled } = start(5000);
        await vi.advanceTimersByTimeAsync(0);
        fake.opts().callback?.("tok");
        fake.opts().callback?.("tok2");
        await vi.advanceTimersByTimeAsync(10_000);
        expect(settled).toHaveBeenCalledTimes(1);
        expect(settled).toHaveBeenCalledWith("ok");
        expect(fake.remove).toHaveBeenCalledTimes(1);
      } finally {
        vi.useRealTimers();
      }
    });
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
