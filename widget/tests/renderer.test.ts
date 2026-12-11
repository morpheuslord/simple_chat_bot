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

describe("MessageRenderer markdown", () => {
  const bot = (text: string) => make().r.renderMessage("bot", text).querySelector(".scb-bubble") as HTMLElement;

  it("renders bold, italic and inline code", () => {
    const b = bot("A **bold** and __also__ and *it* and _too_ with `x < y`.");
    expect(b.querySelectorAll("strong")).toHaveLength(2);
    expect(b.querySelectorAll("em")).toHaveLength(2);
    expect(b.querySelector("code")?.textContent).toBe("x < y");
    expect(b.textContent).toBe("A bold and also and it and too with x < y.");
  });

  it("renders bullet and numbered lists", () => {
    const b = bot("Intro\n- one\n* two\n\n1. first\n2) second");
    expect(b.querySelectorAll("ul > li")).toHaveLength(2);
    expect(b.querySelectorAll("ol > li")).toHaveLength(2);
    expect(b.querySelector("p")?.textContent).toBe("Intro");
  });

  it("handles the Docling shape from the knowledge base", () => {
    const b = bot("- **Why the hours matter**What happens outside nine to six");
    expect(b.querySelector("li strong")?.textContent).toBe("Why the hours matter");
    expect(b.textContent).toBe("Why the hours matterWhat happens outside nine to six");
  });

  it("splits paragraphs on blank lines and keeps line breaks", () => {
    const b = bot("one\ntwo\n\nthree");
    expect(b.querySelectorAll("p")).toHaveLength(2);
    expect(b.querySelector("p")?.textContent).toBe("one\ntwo");
  });

  it("turns headings into bold paragraphs", () => {
    const b = bot("## Pricing\nBody");
    expect(b.querySelector("h1, h2, h3")).toBeNull();
    expect(b.querySelector("p > strong")?.textContent).toBe("Pricing");
    expect(b.textContent).not.toContain("#");
  });

  it("links https labels and drops every other target to plain label text", () => {
    const b = bot("[Go](https://example.com/a) [R](../mssp.html) [J](javascript:alert(1)) [H](http://x.example.com) [D](data:text/html,x)");
    const links = b.querySelectorAll("a");
    expect(links).toHaveLength(1);
    expect(links[0]?.getAttribute("href")).toBe("https://example.com/a");
    expect(links[0]?.rel).toBe("noopener noreferrer nofollow");
    expect(b.textContent).toBe("Go R J H D");
  });

  it("keeps bare https autolinking and does not eat underscores in URLs", () => {
    const b = bot("See https://example.com/a_b_c and **https://example.com/z**.");
    expect(Array.from(b.querySelectorAll("a")).map((a) => a.getAttribute("href"))).toEqual([
      "https://example.com/a_b_c",
      "https://example.com/z",
    ]);
  });

  it("leaves unbalanced markers literal", () => {
    const b = bot("an **unclosed bold, snake_case_name and 2 * 3 * 4 and `tick");
    expect(b.querySelector("strong, em, code")).toBeNull();
    expect(b.textContent).toBe("an **unclosed bold, snake_case_name and 2 * 3 * 4 and `tick");
  });

  it("never creates markup from hostile text", () => {
    const b = bot('<script>alert(1)</script> **<img src=x onerror=alert(2)>** [x](javascript:alert(1)) [<b>y</b>](https://e.example.com)');
    expect(b.querySelector("script, img, b")).toBeNull();
    expect(b.querySelector("[onerror]")).toBeNull();
    expect(b.textContent).toContain("<script>alert(1)</script>");
    expect(b.querySelectorAll("a")).toHaveLength(1);
  });

  it("survives deep nesting and pathological markers fast", () => {
    const start = Date.now();
    const nested = bot(`${"**_".repeat(500)}x${"_**".repeat(500)}`);
    const stars = bot("*".repeat(8000));
    const mix = bot("[a](".repeat(2000) + "_*`".repeat(2000));
    expect(Date.now() - start).toBeLessThan(3000);
    expect(nested.textContent).toContain("x");
    expect(stars.textContent?.length).toBeGreaterThan(0);
    expect(mix.textContent?.length).toBeGreaterThan(0);
  });

  it("clips 8000+ characters of markdown", () => {
    const b = bot("- **item** text\n".repeat(2000));
    expect(b.textContent?.endsWith("…")).toBe(true);
  });

  it("formats bot messages only", () => {
    const { r } = make();
    const text = "**bold** [x](https://e.example.com) - item `c`";
    const user = r.renderMessage("user", text).querySelector(".scb-bubble") as HTMLElement;
    expect(user.querySelector("strong, em, code, li, p")).toBeNull();
    expect(user.textContent).toBe(text);
    const system = r.renderMessage("system", "**x**").querySelector(".scb-bubble") as HTMLElement;
    expect(system.querySelector("strong")).toBeNull();
  });

  it("still draws diagrams between formatted blocks", () => {
    const b = bot("**Before**\n```mermaid\nflowchart LR\nA-->B\n```\n- after");
    expect(b.querySelector("figure.scb-diagram")).not.toBeNull();
    expect(b.querySelector("strong")?.textContent).toBe("Before");
    expect(b.querySelector("li")?.textContent).toBe("after");
  });

  it.each([
    "[Official site](https://good.com'@evil.com/login)",
    "[Official site](https://good.com@evil.com/login)",
    "[Official site](https://user:pw@evil.com/login)",
    '[Official site](https://good.com"onmouseover=x/a)',
    "[Official site](https://good.com/`x)",
    "[Official site](https://good.com/<b>)",
  ])("renders the label as plain text for an unsafe href %j", (md) => {
    const b = bot(md);
    expect(b.querySelector("a")).toBeNull();
    expect(b.textContent).toContain("Official site");
  });

  it("does not linkify bare URLs with userinfo", () => {
    expect(bot("go to https://user:pw@evil.com/x now").querySelector("a")).toBeNull();
    expect(bot("go to https://good.com@evil.com/x now").querySelector("a")).toBeNull();
  });

  it("never nests links inside a link label", () => {
    const b = bot("[see https://good.example.com/x](https://evil.example.com/)");
    const links = b.querySelectorAll("a");
    expect(links).toHaveLength(1);
    expect(links[0]?.querySelector("a")).toBeNull();
    expect(links[0]?.getAttribute("href")).toBe("https://evil.example.com/");
    expect(links[0]?.textContent).toBe("see https://good.example.com/x");
  });

  it.each(["* ", "_ ", "*a ", "_a ", "**a ", "*a b* "])("renders %j repeated to the clip limit quickly", (unit) => {
    const text = unit.repeat(Math.ceil(8000 / unit.length)).slice(0, 8000);
    const start = performance.now();
    bot(text);
    expect(performance.now() - start).toBeLessThan(200);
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
