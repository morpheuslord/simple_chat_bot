// Draws ```mermaid blocks from bot replies. Reply text is untrusted (a
// prompt-injected model can write anything), so a diagram is drawn only when
// its source passes DiagramSource, mermaid runs in strict mode, and its SVG is
// rebuilt node by node through SvgSanitizer before it touches the page. Any
// refusal, error or timeout leaves the source showing as plain text.
import type { MermaidConfig } from "mermaid";

const SVG_NS = "http://www.w3.org/2000/svg";

// Colours and font for one drawing, taken from the bot's palette.
export interface DiagramTheme {
  dark: boolean;
  // The surface the diagram sits on (the bot bubble).
  background: string;
  // Node fill, text on it, borders and connecting lines.
  node: string;
  text: string;
  border: string;
  line: string;
  fontFamily: string;
}

// The two calls we use, so tests can stand in for the real module.
export interface MermaidApi {
  initialize(config: MermaidConfig): void;
  render(id: string, text: string, container?: Element): Promise<{ svg: string }>;
}

export type MermaidLoader = () => Promise<MermaidApi>;

// mermaid is big, so it is only fetched (as separate chunks) for the first diagram.
const loadMermaid: MermaidLoader = async () => (await import("mermaid")).default;

// Decides whether a diagram source may be handed to mermaid at all.
export class DiagramSource {
  static readonly MAX_CHARS = 2000;
  static readonly MAX_LINES = 40;
  static readonly MAX_EDGES = 40;

  // Only the kinds the answer prompt asks for.
  private static readonly HEADER = /^(?:(?:flowchart|graph)(?:\s+(?:TB|TD|BT|RL|LR))?|sequenceDiagram|stateDiagram(?:-v2)?)\s*;?$/;
  private static readonly EDGE = /--|==|->|-\.|~~~/g;
  // Statements that attach behaviour, links or styling; mermaid keywords are case-sensitive.
  private static readonly STATEMENT = /^\s*(?:click|call|callback|link|links|properties|details|classDef|class|cssClass|style|linkStyle)\b/m;
  private static readonly FORBIDDEN: readonly RegExp[] = [
    /%%/, // comments and %%{init}%% directives
    /^\s*---\s*$/m, // YAML front matter carries config too
    /<\s*[a-z!/?]/i, // HTML or XML tags
    /[a-z][a-z0-9+.-]*:\/\//i, // URLs of any scheme
    /\b(?:javascript|vbscript|data)\s*:/i,
    /\b(?:href|src)\b/i,
    /\burl\s*\(/i,
    /@\{/, // shape options, which can name images and icons
    /\b(?:fa[bslrk]?|img|icon|image)\s*:/i,
    /\$\$/, // KaTeX maths
    // eslint-disable-next-line no-control-regex
    /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/,
  ];

  constructor(private readonly source: string) {}

  // Why the source is refused, or null when it may be drawn.
  refusal(): string | null {
    const source = this.source;
    if (source.length > DiagramSource.MAX_CHARS) return "too long";
    const lines = source.split("\n").filter((line) => line.trim() !== "");
    if (lines.length === 0) return "empty";
    if (lines.length > DiagramSource.MAX_LINES) return "too many lines";
    if (!DiagramSource.HEADER.test(lines[0]?.trim() ?? "")) return "unsupported kind";
    if ((source.match(DiagramSource.EDGE) ?? []).length > DiagramSource.MAX_EDGES) return "too many edges";
    if (DiagramSource.STATEMENT.test(source)) return "interactive or styled";
    if (DiagramSource.FORBIDDEN.some((rule) => rule.test(source))) return "unsafe content";
    return null;
  }
}

// Rebuilds mermaid's SVG markup as fresh nodes in our document, keeping only
// plain drawing elements and attributes. Scripts, foreignObject, links, event
// handlers and external references never make it across.
export class SvgSanitizer {
  static readonly MAX_NODES = 6000;
  private static readonly ELEMENTS = new Set([
    "svg", "g", "defs", "marker", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "text", "tspan", "title", "desc",
  ]);
  private static readonly ATTRIBUTES = new Set([
    "id", "class", "d", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "width", "height",
    "viewBox", "points", "transform", "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width",
    "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit", "stroke-opacity", "opacity",
    "marker-start", "marker-mid", "marker-end", "markerWidth", "markerHeight", "markerUnits", "refX", "refY",
    "orient", "text-anchor", "dominant-baseline", "alignment-baseline", "font-size", "font-family",
    "font-weight", "font-style", "dx", "dy", "preserveAspectRatio", "style",
  ]);
  private static readonly NAME = /^[\w\s:.-]*$/;
  private static readonly URL_REF = /url\(\s*([^)]*)\)/gi;
  private static readonly LOCAL_REF = /^#[\w:.-]+$/;
  private static readonly UNSAFE_VALUE = /javascript:|vbscript:|data:|expression\s*\(|@import|\\/i;

  private nodes = 0;

  constructor(private readonly doc: Document) {}

  // A clean <svg> plus the CSS mermaid put in its <style>, or null when the
  // markup is not one well-formed SVG or is too big.
  clean(markup: string): { svg: SVGSVGElement; css: string } | null {
    // No DTDs: mermaid never writes one, and entities could only be used to blow up the parse.
    if (/<!DOCTYPE|<!ENTITY/i.test(markup)) return null;
    const parsed = new DOMParser().parseFromString(markup, "image/svg+xml");
    const root = parsed.documentElement;
    if (root.namespaceURI !== SVG_NS || root.localName !== "svg") return null;
    if (parsed.getElementsByTagName("parsererror").length > 0) return null;
    this.nodes = 0;
    const css: string[] = [];
    const svg = this.copy(root, css);
    if (!svg || this.nodes > SvgSanitizer.MAX_NODES) return null;
    return { svg: svg as SVGSVGElement, css: css.join("\n") };
  }

  // True when every url(...) in a value points inside the document (url(#id)).
  static localRefsOnly(value: string): boolean {
    for (const match of value.matchAll(SvgSanitizer.URL_REF)) {
      const target = (match[1] ?? "").trim().replace(/^['"]|['"]$/g, "");
      if (!SvgSanitizer.LOCAL_REF.test(target)) return false;
    }
    return true;
  }

  private copy(source: Element, css: string[]): Element | null {
    if (++this.nodes > SvgSanitizer.MAX_NODES) return null;
    const name = source.localName;
    if (source.namespaceURI !== SVG_NS) return null;
    if (name === "style") {
      css.push(source.textContent ?? "");
      return null;
    }
    if (!SvgSanitizer.ELEMENTS.has(name)) return null;
    const out = this.doc.createElementNS(SVG_NS, name);
    for (const attr of Array.from(source.attributes)) this.copyAttribute(out, attr);
    for (const child of Array.from(source.childNodes)) {
      if (child.nodeType === 3) {
        out.appendChild(this.doc.createTextNode(child.nodeValue ?? ""));
      } else if (child.nodeType === 1) {
        const kept = this.copy(child as Element, css);
        if (kept) out.appendChild(kept);
      }
    }
    return out;
  }

  private copyAttribute(out: Element, attr: Attr): void {
    const name = attr.localName;
    const value = attr.value;
    if (attr.namespaceURI !== null || !SvgSanitizer.ATTRIBUTES.has(name)) return;
    if (SvgSanitizer.UNSAFE_VALUE.test(value) || !SvgSanitizer.localRefsOnly(value)) return;
    if ((name === "id" || name === "class") && !SvgSanitizer.NAME.test(value)) return;
    if (name === "style") {
      // Through the CSSOM, which the page's CSP allows, never as an attribute.
      (out as SVGElement).style.cssText = value;
      return;
    }
    out.setAttribute(name, value);
  }
}

// Turns diagram figures from "source as text" into drawings, one at a time.
export class DiagramRenderer {
  static readonly TIMEOUT_MS = 6000;
  private static counter = 0;

  private queue: Promise<void> = Promise.resolve();
  private api: Promise<MermaidApi> | null = null;

  constructor(
    private readonly doc: Document,
    private readonly theme: () => DiagramTheme,
    // Called after a drawing replaces the text, e.g. to keep the log scrolled.
    private readonly onDrawn: (figure: HTMLElement) => void = () => undefined,
    private readonly load: MermaidLoader = loadMermaid,
    private readonly timeoutMs: number = DiagramRenderer.TIMEOUT_MS,
  ) {}

  // The figure already shows the source as text; on success the drawing
  // replaces it and the text moves into a "View as text" disclosure.
  draw(figure: HTMLElement, source: string): void {
    if (new DiagramSource(source).refusal() !== null) return;
    figure.dataset.state = "pending";
    this.queue = this.queue.then(() => this.drawNow(figure, source));
  }

  // Resolves when every drawing asked for so far has finished or given up.
  settled(): Promise<void> {
    return this.queue;
  }

  private async drawNow(figure: HTMLElement, source: string): Promise<void> {
    try {
      const svg = await this.withTimeout(this.render(source));
      this.show(figure, svg);
    } catch {
      figure.dataset.state = "text";
    }
  }

  private async render(source: string): Promise<SVGSVGElement> {
    const mermaid = await this.mermaid();
    const theme = this.theme();
    mermaid.initialize(this.config(theme));
    DiagramRenderer.counter += 1;
    const id = `scb-diagram-${DiagramRenderer.counter}`;
    // mermaid measures text in a live element, so it gets an off-screen stage
    // with the same font the drawing will use.
    const stage = this.doc.createElement("div");
    stage.className = "scb-diagram-stage";
    stage.setAttribute("aria-hidden", "true");
    stage.style.fontFamily = theme.fontFamily;
    this.doc.body.appendChild(stage);
    try {
      const { svg } = await mermaid.render(id, source, stage);
      const clean = new SvgSanitizer(this.doc).clean(svg);
      if (!clean || clean.svg.id !== id) throw new Error("unusable svg");
      this.adoptCss(clean.css, id);
      return clean.svg;
    } finally {
      stage.remove();
    }
  }

  private mermaid(): Promise<MermaidApi> {
    if (!this.api) {
      this.api = this.load().catch((error: unknown) => {
        this.api = null; // a failed fetch can be retried by the next diagram
        throw error;
      });
    }
    return this.api;
  }

  private withTimeout<T>(work: Promise<T>): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("timeout")), this.timeoutMs);
      work.then(
        (value) => {
          clearTimeout(timer);
          resolve(value);
        },
        (error: unknown) => {
          clearTimeout(timer);
          reject(error instanceof Error ? error : new Error("render failed"));
        },
      );
    });
  }

  // Strict mode, SVG text labels, no error drawings, and every key locked
  // against in-diagram overrides (DiagramSource refuses those already).
  private config(theme: DiagramTheme): MermaidConfig {
    return {
      startOnLoad: false,
      securityLevel: "strict",
      htmlLabels: false,
      suppressErrorRendering: true,
      logLevel: "fatal",
      maxTextSize: DiagramSource.MAX_CHARS,
      maxEdges: DiagramSource.MAX_EDGES * 2,
      deterministicIds: false,
      theme: "base",
      darkMode: theme.dark,
      fontFamily: theme.fontFamily,
      flowchart: { useMaxWidth: false },
      sequence: { useMaxWidth: false },
      state: { useMaxWidth: false },
      themeVariables: {
        darkMode: theme.dark,
        fontFamily: theme.fontFamily,
        fontSize: "13px",
        background: theme.background,
        primaryColor: theme.node,
        primaryTextColor: theme.text,
        primaryBorderColor: theme.border,
        secondaryColor: theme.node,
        tertiaryColor: theme.background,
        lineColor: theme.line,
        textColor: theme.text,
        mainBkg: theme.node,
        nodeBorder: theme.border,
        clusterBkg: theme.background,
        clusterBorder: theme.line,
        edgeLabelBackground: theme.background,
        actorBkg: theme.node,
        actorBorder: theme.border,
        actorTextColor: theme.text,
        actorLineColor: theme.line,
        signalColor: theme.line,
        signalTextColor: theme.text,
        labelBoxBkgColor: theme.node,
        labelBoxBorderColor: theme.border,
        labelTextColor: theme.text,
        loopTextColor: theme.text,
        noteBkgColor: theme.background,
        noteBorderColor: theme.line,
        noteTextColor: theme.text,
      },
      secure: [
        "secure", "securityLevel", "startOnLoad", "maxTextSize", "maxEdges", "htmlLabels", "theme",
        "themeVariables", "themeCSS", "fontFamily", "darkMode", "dompurifyConfig", "suppressErrorRendering",
        "flowchart", "sequence", "state", "look", "layout", "logLevel", "deterministicIds",
      ],
    };
  }

  // mermaid styles its drawing with a <style> scoped to "#<id>". The embed
  // page's CSP blocks inline <style>, so the rules go into a constructed
  // stylesheet instead, keeping only rules scoped to this drawing and free of
  // external url()s. Without constructable stylesheets the drawing is refused.
  private adoptCss(css: string, id: string): void {
    const view = this.doc.defaultView;
    const Sheet = view?.CSSStyleSheet;
    if (!Sheet || !("adoptedStyleSheets" in this.doc) || !("replaceSync" in Sheet.prototype)) {
      throw new Error("no constructable stylesheets");
    }
    const sheet = new Sheet();
    sheet.replaceSync(css.replace(/@import[^;]*;?/gi, ""));
    const scope = new RegExp(`^#${id}(?![\\w-])`);
    for (let i = sheet.cssRules.length - 1; i >= 0; i -= 1) {
      const rule = sheet.cssRules[i];
      const style = rule instanceof view.CSSStyleRule ? rule : null;
      const scoped = style !== null && style.selectorText.split(",").every((part) => scope.test(part.trim()));
      if (!scoped || !SvgSanitizer.localRefsOnly(style.cssText)) sheet.deleteRule(i);
    }
    this.doc.adoptedStyleSheets = [...this.doc.adoptedStyleSheets, sheet];
  }

  private show(figure: HTMLElement, svg: SVGSVGElement): void {
    const code = figure.querySelector(".scb-code");
    const view = this.doc.createElement("div");
    view.className = "scb-diagram-view";
    // Focusable so a keyboard can scroll a wide diagram.
    view.tabIndex = 0;
    view.setAttribute("role", "img");
    view.setAttribute("aria-label", DiagramRenderer.describe(svg));
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    view.appendChild(svg);
    const details = this.doc.createElement("details");
    details.className = "scb-diagram-source";
    const summary = this.doc.createElement("summary");
    summary.textContent = "View as text";
    details.appendChild(summary);
    if (code) details.appendChild(code);
    figure.replaceChildren(view, details);
    figure.dataset.state = "ready";
    this.onDrawn(figure);
  }

  // A short spoken summary: the labels the drawing shows, in order.
  static describe(svg: SVGSVGElement): string {
    const labels = Array.from(svg.querySelectorAll("text"))
      .map((t) => (t.textContent ?? "").replace(/\s+/g, " ").trim())
      .filter((t) => t !== "");
    const text = Array.from(new Set(labels)).join(", ");
    const clipped = text.length > 300 ? `${text.slice(0, 300)}…` : text;
    return clipped ? `Diagram: ${clipped}` : "Diagram";
  }
}
