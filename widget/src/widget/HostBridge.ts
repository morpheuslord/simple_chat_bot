import type { FrameLayout } from "./types";

// postMessage link to the loader on the host page. Exact origins only.
export class HostBridge {
  constructor(
    private readonly parentOrigin: string | null,
    private readonly win: Window = window,
  ) {}

  // Numbers are rounded to whole pixels; the loader clamps them again.
  post(type: "scb:open" | "scb:close"): void;
  post(type: "scb:resize", data: { height: number }): void;
  post(type: "scb:layout", data: FrameLayout): void;
  post(type: string, data: object = {}): void {
    const parent = this.win.parent;
    if (!this.parentOrigin || parent === this.win) return;
    const message: Record<string, unknown> = { type };
    for (const [key, value] of Object.entries(data)) {
      message[key] = typeof value === "number" ? Math.round(value) : value;
    }
    parent.postMessage(message, this.parentOrigin);
  }

  // Calls back when the loader asks the iframe to toggle.
  listen(onToggle: () => void): void {
    this.win.addEventListener("message", (event: MessageEvent) => {
      if (!this.parentOrigin || event.origin !== this.parentOrigin) return;
      if (event.source !== this.win.parent) return;
      const data: unknown = event.data;
      if (typeof data === "object" && data !== null && (data as { type?: unknown }).type === "scb:toggle") {
        onToggle();
      }
    });
  }
}
