import { describe, expect, it, vi } from "vitest";
import { MessageRenderer } from "../src/widget/MessageRenderer";

const ORIGIN = "https://chat.example.com";
const make = (onEnlarge = vi.fn()) => ({ r: new MessageRenderer(document, ORIGIN, onEnlarge), onEnlarge });

describe("MessageRenderer text", () => {
  it("renders hostile markup as plain text", () => {
    const { r } = make();
    const payload = '<img src=x onerror="alert(1)"><script>alert(2)</script><a href="javascript:alert(3)">x</a>';
    const row = r.renderMessage("bot", payload);
    expect(row.querySelector("img, script, a")).toBeNull();
    expect(row.textContent).toBe(payload);
  });

  it("links bare https URLs only", () => {
    const { r } = make();
    const row = r.renderMessage("bot", "Book at https://example.com/demo?x=1&y=2, or http://plain.example.com or javascript:alert(1).");
    const links = row.querySelectorAll("a");
    expect(links).toHaveLength(1);
    expect(links[0]?.getAttribute("href")).toBe("https://example.com/demo?x=1&y=2");
    expect(links[0]?.textContent).toBe("https://example.com/demo?x=1&y=2");
    expect(links[0]?.rel).toBe("noopener noreferrer nofollow");
    expect(links[0]?.target).toBe("_blank");
    expect(row.textContent).toContain(", or http://plain.example.com or javascript:alert(1).");
  });

  it("handles several links, trailing punctuation and quotes", () => {
    const { r } = make();
    const row = r.renderMessage("bot", 'See (https://a.example.com/x). Also "https://b.example.com"onmouseover="x"!');
    const hrefs = Array.from(row.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    expect(hrefs).toEqual(["https://a.example.com/x", "https://b.example.com/"]);
    expect(row.querySelector("[onmouseover]")).toBeNull();
  });

  it("does not link a scheme with no host", () => {
    const { r } = make();
    expect(r.renderMessage("bot", "https:// nothing, https://").querySelector("a")).toBeNull();
  });

  it("keeps unicode, RTL and emoji intact and sets dir=auto", () => {
    const { r } = make();
    const text = "مرحبا بالعالم ‮evil‬ 你好 👩‍💻";
    const row = r.renderMessage("bot", text);
    expect(row.textContent).toBe(text);
    expect(row.querySelector(".scb-bubble")?.getAttribute("dir")).toBe("auto");
  });

  it("handles empty text", () => {
    expect(make().r.renderMessage("system", "").textContent).toBe("");
  });

  it("clips huge replies", () => {
    const row = make().r.renderMessage("bot", "a".repeat(1_000_000));
    expect(row.textContent?.length).toBe(8001);
  });

  it("links in a very long url-heavy reply stay fast and bounded", () => {
    const text = "https://example.com/a ".repeat(2000);
    const start = Date.now();
    make().r.renderMessage("bot", text);
    expect(Date.now() - start).toBeLessThan(2000);
  });
});

describe("MessageRenderer images", () => {
  it("renders thumbnails with captions as text", () => {
    const { r } = make();
    const row = r.renderMessage("bot", "pic", [{ url: "https://chat.example.com/a.png", caption: '<b onclick="x">Diagram</b>' }]);
    const img = row.querySelector("img");
    expect(img?.getAttribute("src")).toBe("https://chat.example.com/a.png");
    expect(img?.alt).toBe('<b onclick="x">Diagram</b>');
    expect(row.querySelector("figcaption")?.textContent).toBe('<b onclick="x">Diagram</b>');
    expect(row.querySelector("b")).toBeNull();
  });

  it("accepts same-origin relative media urls", () => {
    const row = make().r.renderMessage("bot", "pic", [{ url: "/v1/media/abc?sig=t.k", caption: null }]);
    expect(row.querySelector("img")?.getAttribute("src")).toBe(`${ORIGIN}/v1/media/abc?sig=t.k`);
    expect(row.querySelector("figcaption")).toBeNull();
    expect(row.querySelector("img")?.alt).toBe("Image");
  });

  it.each(["javascript:alert(1)", "data:image/svg+xml,<svg onload=alert(1)>", "http://evil.example.com/a.png", "https://evil.example.com/a.png", "http://chat.example.com/a.png", "//evil.example.com/a.png", "blob:x", "ftp://x/y"])(
    "drops unsafe image url %j",
    (url) => {
      const row = make().r.renderMessage("bot", "pic", [{ url, caption: "c" }]);
      expect(row.querySelector("img")).toBeNull();
    },
  );

  it("shows at most six images", () => {
    const images = Array.from({ length: 20 }, (_, i) => ({ url: `https://chat.example.com/${i}.png`, caption: null }));
    expect(make().r.renderMessage("bot", "pics", images).querySelectorAll("img")).toHaveLength(6);
  });

  it("calls onEnlarge when a thumbnail is clicked", () => {
    const { r, onEnlarge } = make();
    const row = r.renderMessage("bot", "pic", [{ url: "https://chat.example.com/a.png", caption: "Cap" }]);
    row.querySelector("button")?.click();
    expect(onEnlarge).toHaveBeenCalledWith({ url: "https://chat.example.com/a.png", caption: "Cap" });
  });
});
