import { vi } from "vitest";
import { ChatApi } from "../src/widget/ChatApi";
import { ChatController, type Connectivity } from "../src/widget/ChatController";
import { ChatPanel, type PanelMode } from "../src/widget/ChatPanel";
import { HostBridge } from "../src/widget/HostBridge";
import { SessionManager } from "../src/widget/SessionManager";
import { TurnstileGate } from "../src/widget/TurnstileGate";
import type { ScbConfig } from "../src/widget/types";

export function makeConfig(overrides: Partial<ScbConfig> = {}): ScbConfig {
  return {
    bot_id: "b_test",
    ticket: "ticket-1",
    allowed_origins: ["https://www.example.com"],
    turnstile_site_key: "site-key",
    look: { title: "Acme Bot", colors: { accent: "#112233" } },
    messages: { greeting: "Hello there", privacy_notice: "We keep logs for 30 days." },
    max_message_chars: 500,
    ...overrides,
  };
}

export function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export interface Call {
  path: string;
  headers: Record<string, string>;
  body: Record<string, unknown>;
}

type Handler = (call: Call) => Response | Promise<Response>;

// A scriptable stand-in for the public API.
export class FakeServer {
  calls: Call[] = [];
  private chatQueue: Handler[] = [];
  private keyCounter = 0;
  verifyBody = { expires_in: 600, messages_left: 10 };
  challengeHandler: Handler = () => jsonResponse({ challenge_id: "c1", nonce: "nonce-1", action: "chat" });
  verifyHandler: Handler = () =>
    jsonResponse({ session_key: `key-${++this.keyCounter}`, ...this.verifyBody });
  defaultChat: Handler = () =>
    jsonResponse({ reply: "Sure.", label: "answered", images: [], messages_left: 9, notice: null });

  queueChat(...handlers: Handler[]): void {
    this.chatQueue.push(...handlers);
  }

  count(path: string): number {
    return this.calls.filter((c) => c.path === path).length;
  }

  fetch: typeof fetch = async (input, init) => {
    const path = String(input);
    const call: Call = {
      path,
      headers: (init?.headers ?? {}) as Record<string, string>,
      body: JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>,
    };
    this.calls.push(call);
    if (path === "/v1/session/challenge") return this.challengeHandler(call);
    if (path === "/v1/session/verify") return this.verifyHandler(call);
    if (path === "/v1/chat") return (this.chatQueue.shift() ?? this.defaultChat)(call);
    return jsonResponse({ error: "bad_request" }, 400);
  };
}

export interface TurnstileCall {
  container: HTMLElement;
  options: Record<string, unknown>;
}

export function installTurnstile(behaviour: "pass" | "fail" = "pass"): { calls: TurnstileCall[]; remove: ReturnType<typeof vi.fn> } {
  const calls: TurnstileCall[] = [];
  const remove = vi.fn();
  (window as unknown as { turnstile: unknown }).turnstile = {
    render: (container: HTMLElement, options: Record<string, unknown>) => {
      calls.push({ container, options });
      queueMicrotask(() => {
        if (behaviour === "pass") (options.callback as (t: string) => void)("ts-token");
        else for (let i = 0; i < 3; i += 1) (options["error-callback"] as () => void)();
      });
      return "widget-1";
    },
    remove,
  };
  return { calls, remove };
}

// A stand-in for the browser's online flag and its "online" event.
export class FakeNetwork implements Connectivity {
  up = true;
  private listeners: (() => void)[] = [];

  online(): boolean {
    return this.up;
  }

  onOnline(fn: () => void): void {
    this.listeners.push(fn);
  }

  // The connection comes back.
  restore(): void {
    this.up = true;
    for (const fn of this.listeners) fn();
  }
}

export interface Harness {
  server: FakeServer;
  controller: ChatController;
  panel: ChatPanel;
  session: SessionManager;
  host: HTMLElement;
  timers: (() => void)[];
  // The delay each entry of `timers` was set with, in the same order.
  delays: number[];
  // Timers that were cleared; firing them is skipped by fire().
  cleared: Set<number>;
  // Runs the not-yet-cleared timers set with this delay, once each.
  fire(ms: number): void;
  net: FakeNetwork;
  turnstile: ReturnType<typeof installTurnstile>;
  clock: { now: number };
  // Stands in for location.reload(); the next buildHarness plays the new page.
  reload: ReturnType<typeof vi.fn>;
  send(text: string): Promise<void>;
  texts(): string[];
}

export function buildHarness(
  opts: {
    mode?: PanelMode;
    config?: Partial<ScbConfig>;
    server?: FakeServer;
    turnstile?: "pass" | "fail";
    clock?: { now: number };
    storage?: Storage | null;
    net?: FakeNetwork;
  } = {},
): Harness {
  const server = opts.server ?? new FakeServer();
  const config = makeConfig(opts.config);
  const clock = opts.clock ?? { now: 1_000_000 };
  const timers: (() => void)[] = [];
  const delays: number[] = [];
  const cleared = new Set<number>();
  const fired = new Set<number>();
  const net = opts.net ?? new FakeNetwork();
  const turnstile = installTurnstile(opts.turnstile ?? "pass");
  const reload = vi.fn();
  const storage = opts.storage === undefined ? window.sessionStorage : opts.storage;
  const session = new SessionManager(config.bot_id, storage, () => clock.now);
  document.body.replaceChildren();
  const host = document.body.appendChild(document.createElement("div"));
  const controller = new ChatController(
    config,
    new ChatApi("", server.fetch),
    session,
    new TurnstileGate(config.turnstile_site_key, document),
    new HostBridge(null),
    {
      set: (fn, ms) => {
        delays.push(ms);
        return timers.push(fn) - 1;
      },
      clear: (handle) => cleared.add(handle as number),
    },
    reload,
    net,
  );
  const panel = new ChatPanel(host, config, opts.mode ?? "panel", controller.panelEvents());
  controller.bind(panel);
  controller.start();
  return {
    server,
    controller,
    panel,
    session,
    host,
    timers,
    delays,
    cleared,
    fire: (ms) => {
      const due = delays.flatMap((d, i) => (d === ms && !cleared.has(i) && !fired.has(i) ? [i] : []));
      for (const i of due) {
        fired.add(i);
        timers[i]?.();
      }
    },
    net,
    turnstile,
    clock,
    reload,
    send: (text) => controller.handleSend(text),
    texts: () => Array.from(host.querySelectorAll(".scb-msg")).map((m) => m.textContent ?? ""),
  };
}

// Lets queued promises and microtasks settle.
export async function settle(): Promise<void> {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
  await new Promise((r) => setTimeout(r, 0));
}
