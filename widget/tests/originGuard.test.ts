import { describe, expect, it } from "vitest";
import { OriginGuard } from "../src/widget/OriginGuard";

const guard = new OriginGuard(["https://www.example.com", "https://*.shop.example.org", "http://localhost:3000"]);

describe("OriginGuard.allows", () => {
  it("accepts an exact origin, ignoring path and case", () => {
    expect(guard.allows("https://www.example.com")).toBe(true);
    expect(guard.allows("https://WWW.Example.com/some/page?x=1")).toBe(true);
  });

  it.each([
    "https://example.com",
    "http://www.example.com",
    "https://www.example.com:8443",
    "https://www.example.com.evil.com",
    "https://evilwww.example.com",
    "https://www-example.com",
    "https://www.example.com@evil.com",
    "https://evil.com/https://www.example.com",
    "null",
    "",
    "javascript:alert(1)",
    "data:text/html,hi",
    "file:///etc/passwd",
    "not a url",
  ])("rejects hostile origin %j", (origin) => {
    expect(guard.allows(origin)).toBe(false);
  });

  it("rejects null and undefined", () => {
    expect(guard.allows(null)).toBe(false);
    expect(guard.allows(undefined)).toBe(false);
  });

  it("matches wildcard subdomains but never the bare domain", () => {
    expect(guard.allows("https://a.shop.example.org")).toBe(true);
    expect(guard.allows("https://a.b.shop.example.org")).toBe(true);
    expect(guard.allows("https://shop.example.org")).toBe(false);
    expect(guard.allows("https://evilshop.example.org")).toBe(false);
    expect(guard.allows("https://a.shop.example.org.evil.com")).toBe(false);
    expect(guard.allows("http://a.shop.example.org")).toBe(false);
    expect(guard.allows("https://a.shop.example.org:444")).toBe(false);
  });

  it("supports an explicit port on a wildcard", () => {
    const g = new OriginGuard(["https://*.example.com:8443"]);
    expect(g.allows("https://a.example.com:8443")).toBe(true);
    expect(g.allows("https://a.example.com")).toBe(false);
  });

  it("allows exact localhost entries with the right port only", () => {
    expect(guard.allows("http://localhost:3000")).toBe(true);
    expect(guard.allows("http://localhost:3001")).toBe(false);
    expect(guard.allows("https://localhost:3000")).toBe(false);
  });

  it("ignores junk entries instead of treating them as allow-all", () => {
    const junk = new OriginGuard(["*", "", "https://*", "not a url", 42 as unknown as string, "https://*.com/x"]);
    expect(junk.allows("https://anything.com")).toBe(false);
    expect(junk.allows("https://a.com")).toBe(false);
  });

  it("allows nothing when the list is empty", () => {
    expect(new OriginGuard([]).allows("https://www.example.com")).toBe(false);
  });
});

describe("OriginGuard.checkContext", () => {
  const ok = "https://www.example.com";

  it("passes when ancestors and referrer are allowed", () => {
    expect(guard.checkContext([ok], `${ok}/page`)).toBe(true);
  });

  it("passes with allowed ancestors and no referrer (policy stripped it)", () => {
    expect(guard.checkContext([ok], "")).toBe(true);
  });

  it("fails when the referrer disagrees even if ancestors look fine", () => {
    expect(guard.checkContext([ok], "https://evil.com/")).toBe(false);
  });

  it("fails when any nested ancestor is not allowed", () => {
    expect(guard.checkContext([ok, "https://evil.com"], ok)).toBe(false);
    expect(guard.checkContext(["https://evil.com", ok], ok)).toBe(false);
  });

  it("fails on a null ancestor", () => {
    expect(guard.checkContext(["null"], ok)).toBe(false);
  });

  it("without ancestorOrigins it needs an allowed referrer", () => {
    expect(guard.checkContext(null, `${ok}/x`)).toBe(true);
    expect(guard.checkContext(null, "")).toBe(false);
    expect(guard.checkContext(null, "https://www.example.com.evil.com/")).toBe(false);
  });

  it("treats an empty ancestor list like a missing one", () => {
    expect(guard.checkContext([], "")).toBe(false);
    expect(guard.checkContext([], ok)).toBe(true);
  });

  it("fails on a garbage referrer", () => {
    expect(guard.checkContext(null, "garbage")).toBe(false);
    expect(guard.checkContext([ok], "garbage")).toBe(false);
  });
});

describe("OriginGuard.parentOrigin", () => {
  it("prefers the nearest ancestor, then the referrer", () => {
    expect(OriginGuard.parentOrigin(["https://a.com", "https://b.com"], "https://c.com/x")).toBe("https://a.com");
    expect(OriginGuard.parentOrigin(null, "https://c.com/x")).toBe("https://c.com");
    expect(OriginGuard.parentOrigin(null, "")).toBeNull();
    expect(OriginGuard.parentOrigin(["null"], "")).toBeNull();
  });
});
