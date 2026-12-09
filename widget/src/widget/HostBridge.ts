// postMessage link to the loader on the host page. Exact origins only.
export class HostBridge {
  constructor(
    private readonly parentOrigin: string | null,
    private readonly win: Window = window,
  ) {}

  post(type: "scb:open" | "scb:close" | "scb:resize", height?: number): void {
    const parent = this.win.parent;
    if (!this.parentOrigin || parent === this.win) return;
    const message: { type: string; height?: number } = { type };
    if (height !== undefined) message.height = Math.round(height);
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
