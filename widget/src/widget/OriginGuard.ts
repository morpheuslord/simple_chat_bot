// Decides whether the page that framed us is one of the bot's allowed sites.

export class OriginGuard {
  private readonly exact = new Set<string>();
  private readonly wildcards: { scheme: string; suffix: string; port: string }[] = [];

  constructor(allowed: readonly string[]) {
    for (const entry of allowed) this.addEntry(entry);
  }

  private addEntry(entry: string): void {
    if (typeof entry !== "string") return;
    const wild = /^(https?):\/\/\*\.([^/*:]+)(?::(\d+))?$/i.exec(entry);
    if (wild) {
      const [, scheme = "", host = "", port = ""] = wild;
      this.wildcards.push({
        scheme: `${scheme.toLowerCase()}:`,
        suffix: `.${host.toLowerCase()}`,
        port,
      });
      return;
    }
    const origin = OriginGuard.originOf(entry);
    if (origin) this.exact.add(origin);
  }

  // Returns a normalised origin, or null for "null", junk or opaque values.
  static originOf(value: string | null | undefined): string | null {
    if (!value) return null;
    try {
      const url = new URL(value);
      if (url.protocol !== "https:" && url.protocol !== "http:") return null;
      return url.origin;
    } catch {
      return null;
    }
  }

  allows(origin: string | null | undefined): boolean {
    const normalised = OriginGuard.originOf(origin);
    if (!normalised) return false;
    if (this.exact.has(normalised)) return true;
    const url = new URL(normalised);
    return this.wildcards.some(
      (w) => url.protocol === w.scheme && url.port === w.port && url.hostname.endsWith(w.suffix),
    );
  }

  // Every ancestor must be allowed. Without ancestorOrigins (Firefox) the
  // referrer must be present and allowed. A referrer, when sent, must match too.
  checkContext(ancestors: readonly string[] | null, referrer: string): boolean {
    const referrerOrigin = referrer ? OriginGuard.originOf(referrer) : null;
    if (referrer && !referrerOrigin) return false;
    if (ancestors && ancestors.length > 0) {
      if (!ancestors.every((o) => this.allows(o))) return false;
      return referrerOrigin === null || this.allows(referrerOrigin);
    }
    return referrerOrigin !== null && this.allows(referrerOrigin);
  }

  // The origin to use as postMessage target, or null when unknown.
  static parentOrigin(ancestors: readonly string[] | null, referrer: string): string | null {
    const first = ancestors && ancestors.length > 0 ? ancestors[0] : referrer;
    return OriginGuard.originOf(first);
  }
}
