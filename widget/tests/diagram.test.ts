import { afterEach, describe, expect, it, vi } from "vitest";
import { DiagramRenderer, DiagramSource, SvgSanitizer, type DiagramTheme, type MermaidApi } from "../src/widget/DiagramRenderer";
import { MessageRenderer } from "../src/widget/MessageRenderer";

const ORIGIN = "https://chat.example.com";
const F = "```";
const FLOW = "flowchart LR\n  A[Create account] --> B[Verify email]";
const THEME: DiagramTheme = {
  dark: false,
  background: "#f1f2f3",
  node: "#ffffff",
  text: "#111827",
  border: "#2563eb",
  line: "#5b6170",
  fontFamily: "system-ui",
};

// What mermaid returns for FLOW: a scoped <style> plus plain drawing elements.
const svgFor = (id: string, extra = ""): string =>
  `<svg xmlns="http://www.w3.org/2000/svg" id="${id}" viewBox="0 0 200 40" style="max-width: 200px;">` +
  `<style>#${id}{font-family:system-ui;}#${id} .node rect{fill:#fff;stroke:#2563eb;}.leak{fill:red}` +
  `#${id} .bg{background:url(https://evil.example/x.png)}</style>` +
  `<g class="node"><rect width="80" height="30" marker-end="url(#${id}_arrow)"/><text>Create account</text></g>` +
  `<g class="node"><rect x="110" width="80" height="30"/><text>Verify email</text></g>${extra}</svg>`;

class FakeMermaid implements MermaidApi {
  calls: { id: string; text: string }[] = [];
  configs: unknown[] = [];
  constructor(private readonly make: (id: string) => string | Promise<string> = (id) => svgFor(id)) {}
  initialize(config: object): void {
    this.configs.push(config);
  }
  async render(id: string, text: string): Promise<{ svg: string }> {
    this.calls.push({ id, text });
    return { svg: await this.make(id) };
  }
}

const block = (source: string): string => `${F}mermaid\n${source}\n${F}`;

function setup(mermaid: MermaidApi = new FakeMermaid(), timeoutMs = 2000) {
  const load = vi.fn(async () => mermaid);
  const onDrawn = vi.fn();
  const diagrams = new DiagramRenderer(document, () => THEME, onDrawn, load, timeoutMs);
  const renderer = new MessageRenderer(document, ORIGIN, () => undefined, null, diagrams);
  return { diagrams, renderer, load, onDrawn };
}

afterEach(() => {
  document.adoptedStyleSheets = [];
  document.body.replaceChildren();
});

describe("DiagramSource", () => {
  it.each([
    FLOW,
    "graph TD\n A-->B",
    "flowchart\n A-->B",
    "sequenceDiagram\n  V->>W: Types a question",
    "stateDiagram-v2\n  [*] --> Draft",
    "\n\nflowchart LR\n A-->B",
  ])("accepts the supported kinds: %s", (source) => {
    expect(new DiagramSource(source).refusal()).toBeNull();
  });

  it.each([
    ["%%{init: {'securityLevel':'loose'}}%%\nflowchart LR\n A-->B", "init directive"],
    ["flowchart LR\n A-->B\n %% a comment", "comment"],
    ["---\nconfig:\n  securityLevel: loose\n---\nflowchart LR\n A-->B", "front matter"],
    ["flowchart LR\n A-->B\n click A \"javascript:alert(1)\"", "click"],
    ["flowchart LR\n A-->B\n click A call alert()", "call"],
    ["flowchart LR\n A[<script>alert(1)</script>]", "script tag"],
    ["flowchart LR\n A[<img src=x onerror=alert(1)>]", "html"],
    ["flowchart LR\n A[See https://evil.example]", "url"],
    ["flowchart LR\n A[javascript:alert(1)]", "javascript scheme"],
    ["flowchart LR\n A[data:text/html,hi]", "data scheme"],
    ["flowchart LR\n A[x] \n style A fill:url(https://e.x)", "style"],
    ["flowchart LR\n classDef bad fill:#f00\n A-->B", "classDef"],
    ["flowchart LR\n linkStyle 0 stroke:red\n A-->B", "linkStyle"],
    ["flowchart LR\n A@{ img: \"https://e.x/a.png\" }", "shape options"],
    ["flowchart LR\n A[fa:fa-car Car]", "icon font"],
    ["flowchart LR\n A[$$x^2$$]", "maths"],
    ["sequenceDiagram\n link V: Docs @ https://e.x", "sequence link"],
    ["flowchart LR\n A[href]", "href"],
    ["flowchart LR\n A[\u0007bell]", "control character"],
    ["pie\n \"a\": 1", "unsupported kind"],
    ["classDiagram\n A <|-- B", "unsupported kind"],
    ["", "empty"],
    ["   \n  ", "empty"],
  ])("refuses %j (%s)", (source) => {
    expect(new DiagramSource(source).refusal()).not.toBeNull();
  });

  it("refuses huge and node-heavy sources", () => {
    expect(new DiagramSource(`flowchart LR\n${"A".repeat(3000)}`).refusal()).toBe("too long");
    const lines = Array.from({ length: 60 }, (_, i) => `  A${i}`).join("\n");
    expect(new DiagramSource(`flowchart LR\n${lines}`).refusal()).toBe("too many lines");
    expect(new DiagramSource(`flowchart LR\n  ${"A-->".repeat(60)}B`).refusal()).toBe("too many edges");
  });
});

describe("SvgSanitizer", () => {
  const clean = (markup: string) => new SvgSanitizer(document).clean(markup);

  it("keeps drawing elements and pulls the CSS out of <style>", () => {
    const result = clean(svgFor("d1"));
    expect(result).not.toBeNull();
    expect(result!.svg.querySelectorAll("rect")).toHaveLength(2);
    expect(result!.svg.querySelector("style")).toBeNull();
    expect(result!.css).toContain("#d1 .node rect");
    expect(result!.svg.querySelector("rect")?.getAttribute("marker-end")).toBe("url(#d1_arrow)");
    expect(result!.svg.style.maxWidth).toBe("200px");
  });

  it("strips scripts, foreignObject, links, handlers and external references", () => {
    const hostile =
      `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" id="d2" onload="alert(1)">` +
      `<script>alert(2)</script><foreignObject><div xmlns="http://www.w3.org/1999/xhtml">hi<img src="x" onerror="alert(3)"/></div></foreignObject>` +
      `<a href="javascript:alert(4)"><text>click</text></a><image href="https://evil.example/a.png"/>` +
      `<use xlink:href="#d2"/><rect onclick="alert(5)" fill="url(https://evil.example/p)" style="fill:url(https://e.x/a)"/>` +
      `<rect class="ok" fill="javascript:alert(6)" stroke="#000" style="stroke:blue"/>` +
      `<g id="bad&quot;id" class="x y"><text>kept</text></g><animate attributeName="href" to="javascript:alert(7)"/></svg>`;
    const result = clean(hostile)!;
    const html = new XMLSerializer().serializeToString(result.svg);
    expect(html).not.toMatch(/script|foreignObject|onload|onclick|onerror|javascript|evil\.example|href|<a|<image|<use|animate/i);
    const rects = result.svg.querySelectorAll("rect");
    expect(rects).toHaveLength(2);
    expect(rects[0]?.getAttribute("fill")).toBeNull();
    expect(rects[0]?.getAttribute("style")).toBeNull();
    expect(rects[1]?.getAttribute("stroke")).toBe("#000");
    expect((rects[1] as SVGElement).style.stroke).toBe("blue");
    expect(result.svg.textContent).toContain("kept");
  });

  it("refuses markup that is not one well-formed SVG", () => {
    expect(clean("<html><body>hi</body></html>")).toBeNull();
    expect(clean("<svg xmlns='http://www.w3.org/2000/svg'><g></svg>")).toBeNull();
    expect(clean("not markup at all")).toBeNull();
    expect(clean('<svg id="x"></svg>')).toBeNull(); // no SVG namespace
    const bomb = '<!DOCTYPE svg [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;">]><svg xmlns="http://www.w3.org/2000/svg"><text>&b;</text></svg>';
    expect(clean(bomb)).toBeNull();
  });

  it("refuses absurdly large drawings", () => {
    const many = "<g/>".repeat(SvgSanitizer.MAX_NODES + 10);
    expect(clean(`<svg xmlns="http://www.w3.org/2000/svg">${many}</svg>`)).toBeNull();
  });

  it("only accepts url(#local) references", () => {
    expect(SvgSanitizer.localRefsOnly('url(#a) url("#b-c_1")')).toBe(true);
    expect(SvgSanitizer.localRefsOnly("url(https://e.x)")).toBe(false);
    expect(SvgSanitizer.localRefsOnly("url( //e.x/a )")).toBe(false);
    expect(SvgSanitizer.localRefsOnly("plain")).toBe(true);
  });
});

describe("MessageRenderer with diagrams", () => {
  it("draws a closed mermaid block between text, in strict mode", async () => {
    const mermaid = new FakeMermaid();
    const { renderer, diagrams, onDrawn } = setup(mermaid);
    const row = renderer.renderMessage("bot", `Onboarding:\n${block(FLOW)}\nSee https://example.com/docs.`);
    const figure = row.querySelector<HTMLElement>(".scb-diagram")!;
    expect(figure.dataset.state).toBe("pending");
    await diagrams.settled();
    expect(figure.dataset.state).toBe("ready");
    expect(mermaid.calls).toEqual([{ id: expect.stringMatching(/^scb-diagram-\d+$/), text: FLOW }]);
    expect(mermaid.configs[0]).toMatchObject({ securityLevel: "strict", htmlLabels: false, startOnLoad: false, theme: "base" });
    const view = figure.querySelector(".scb-diagram-view")!;
    expect(view.getAttribute("role")).toBe("img");
    expect(view.getAttribute("aria-label")).toBe("Diagram: Create account, Verify email");
    expect(view.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    const details = figure.querySelector("details.scb-diagram-source")!;
    expect(details.querySelector("summary")?.textContent).toBe("View as text");
    expect(details.querySelector("code")?.textContent).toBe(FLOW);
    expect(row.querySelector("a")?.getAttribute("href")).toBe("https://example.com/docs");
    expect(row.querySelector(".scb-bubble")?.firstChild?.textContent).toBe("Onboarding:");
    expect(onDrawn).toHaveBeenCalledWith(figure);
  });

  it("adopts only the CSS scoped to the drawing, without external urls", async () => {
    const { renderer, diagrams } = setup();
    renderer.renderMessage("bot", block(FLOW));
    await diagrams.settled();
    const sheet = document.adoptedStyleSheets.at(-1)!;
    const rules = Array.from(sheet.cssRules).map((r) => r.cssText);
    expect(rules.length).toBe(2);
    expect(rules.every((r) => r.startsWith("#scb-diagram-"))).toBe(true);
    expect(rules.join(" ")).not.toMatch(/leak|evil/);
  });

  it("loads mermaid once for several diagrams and draws them in order", async () => {
    const mermaid = new FakeMermaid();
    const { renderer, diagrams, load } = setup(mermaid);
    const second = "sequenceDiagram\n  V->>W: Hi";
    const row = renderer.renderMessage("bot", `${block(FLOW)}\nand\n${block(second)}`);
    await diagrams.settled();
    expect(load).toHaveBeenCalledTimes(1);
    expect(mermaid.calls.map((c) => c.text)).toEqual([FLOW, second]);
    expect(Array.from(row.querySelectorAll<HTMLElement>(".scb-diagram")).map((f) => f.dataset.state)).toEqual(["ready", "ready"]);
    expect(row.textContent).toContain("and");
  });

  it("keeps diagrams next to images", async () => {
    const { renderer, diagrams } = setup();
    const row = renderer.renderMessage("bot", block(FLOW), [{ url: `${ORIGIN}/a.png`, caption: "Panel" }]);
    await diagrams.settled();
    expect(row.querySelector(".scb-diagram")?.getAttribute("data-state")).toBe("ready");
    expect(row.querySelector(".scb-images img")?.getAttribute("src")).toBe(`${ORIGIN}/a.png`);
  });

  it("shows invalid syntax as text when mermaid throws", async () => {
    const broken = new FakeMermaid(() => {
      throw new Error("Parse error on line 2");
    });
    const { renderer, diagrams } = setup(broken);
    const row = renderer.renderMessage("bot", block("flowchart LR\n  A[ -->"));
    await diagrams.settled();
    const figure = row.querySelector<HTMLElement>(".scb-diagram")!;
    expect(figure.dataset.state).toBe("text");
    expect(figure.querySelector("code")?.textContent).toBe("flowchart LR\n  A[ -->");
    expect(figure.querySelector("svg, details")).toBeNull();
  });

  it("falls back to text when mermaid hangs, fails to load, or returns junk", async () => {
    const hang = new FakeMermaid(() => new Promise<string>(() => undefined));
    const slow = setup(hang, 20);
    const a = slow.renderer.renderMessage("bot", block(FLOW));
    await slow.diagrams.settled();
    expect(a.querySelector<HTMLElement>(".scb-diagram")?.dataset.state).toBe("text");

    const offline = new DiagramRenderer(document, () => THEME, undefined, () => Promise.reject(new Error("chunk 404")));
    const b = new MessageRenderer(document, ORIGIN, () => undefined, null, offline).renderMessage("bot", block(FLOW));
    await offline.settled();
    expect(b.querySelector<HTMLElement>(".scb-diagram")?.dataset.state).toBe("text");

    for (const junk of ["<html>nope</html>", `<svg xmlns="http://www.w3.org/2000/svg" id="someone-else"/>`]) {
      const odd = setup(new FakeMermaid(() => junk));
      const c = odd.renderer.renderMessage("bot", block(FLOW));
      await odd.diagrams.settled();
      expect(c.querySelector<HTMLElement>(".scb-diagram")?.dataset.state).toBe("text");
    }
  });

  it("never hands refused sources to mermaid", async () => {
    const mermaid = new FakeMermaid();
    const { renderer, diagrams, load } = setup(mermaid);
    const attacks = [
      "%%{init: {'securityLevel':'loose'}}%%\nflowchart LR\n A-->B",
      "flowchart LR\n A-->B\n click A \"javascript:alert(1)\"",
      "flowchart LR\n A[<script>alert(1)</script>]",
      `flowchart LR\n${"  A-->B\n".repeat(500)}`,
    ];
    const row = renderer.renderMessage("bot", attacks.map(block).join("\n"));
    await diagrams.settled();
    expect(load).not.toHaveBeenCalled();
    expect(mermaid.calls).toEqual([]);
    const figures = Array.from(row.querySelectorAll<HTMLElement>(".scb-diagram"));
    expect(figures.every((f) => f.dataset.state === "text")).toBe(true);
    expect(row.querySelector("script")).toBeNull();
    expect(row.textContent).toContain("<script>alert(1)</script>");
  });

  it("caps the number of diagrams per message", async () => {
    const { renderer, diagrams } = setup();
    const row = renderer.renderMessage("bot", Array.from({ length: 6 }, () => block(FLOW)).join("\n"));
    await diagrams.settled();
    expect(row.querySelectorAll(".scb-diagram")).toHaveLength(3);
    expect(row.textContent).toContain("```mermaid");
  });

  it("leaves an unclosed (cut-off) block as plain text", async () => {
    const { renderer, diagrams, load } = setup();
    const text = `Steps:\n${F}mermaid\nflowchart LR\n  A[Create acc`;
    const row = renderer.renderMessage("bot", text);
    await diagrams.settled();
    expect(row.querySelector(".scb-diagram")).toBeNull();
    expect(row.textContent).toBe(text);
    expect(load).not.toHaveBeenCalled();
  });

  it("shows diagram sources as text only when diagrams are off", () => {
    const renderer = new MessageRenderer(document, ORIGIN);
    const row = renderer.renderMessage("bot", `Hi\n${block(FLOW)}`);
    const figure = row.querySelector<HTMLElement>(".scb-diagram")!;
    expect(figure.dataset.state).toBe("text");
    expect(figure.querySelector("code")?.textContent).toBe(FLOW);
    expect(figure.querySelector("svg")).toBeNull();
  });

  it("never turns visitor or system text into diagrams", () => {
    const { renderer, load } = setup();
    for (const role of ["user", "system"] as const) {
      const row = renderer.renderMessage(role, block(FLOW));
      expect(row.querySelector(".scb-diagram")).toBeNull();
      expect(row.textContent).toBe(block(FLOW));
    }
    expect(load).not.toHaveBeenCalled();
  });

  it("keeps hostile text around a diagram as text", async () => {
    const { renderer, diagrams } = setup();
    const evil = '<img src=x onerror="alert(1)">';
    const row = renderer.renderMessage("bot", `${evil}\n${block(FLOW)}\n${evil}`);
    await diagrams.settled();
    expect(row.querySelector("img")).toBeNull();
    expect(row.textContent?.split(evil)).toHaveLength(3);
  });
});
