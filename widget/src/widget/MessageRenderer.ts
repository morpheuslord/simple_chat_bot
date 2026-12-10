import type { DiagramRenderer } from "./DiagramRenderer";
import type { ReplyImage, Role } from "./types";

const MAX_TEXT_CHARS = 8000;
const MAX_IMAGES = 6;
const MAX_DIAGRAMS = 3;
// A closed ```mermaid fence. An unclosed one (a cut-off reply) never matches,
// so it stays plain text.
const DIAGRAM_FENCE = /```mermaid[^\S\n]*\n([\s\S]*?)\n[^\S\n]*```/g;
const URL_PATTERN = /https:\/\/[^\s<>"'`]+/g;
const TRAILING_PUNCTUATION = /[.,;:!?)\]}]+$/;

// Builds message DOM. Server text only ever goes in through text nodes.
export class MessageRenderer {
  constructor(
    private readonly doc: Document = document,
    private readonly pageOrigin: string = document.location?.origin ?? "",
    private readonly onEnlarge: (image: ReplyImage) => void = () => undefined,
    // Builds the small bot avatar shown beside bot messages, if any.
    private readonly avatar: (() => HTMLElement) | null = null,
    // Draws ```mermaid blocks in bot replies; null shows them as text only.
    private readonly diagrams: DiagramRenderer | null = null,
  ) {}

  renderMessage(role: Role, text: string, images: readonly ReplyImage[] = []): HTMLElement {
    const row = this.doc.createElement("div");
    row.className = `scb-msg scb-${role}`;
    if (role === "bot" && this.avatar) row.appendChild(this.avatar());
    const stack = this.doc.createElement("div");
    stack.className = "scb-stack";
    const bubble = this.doc.createElement("div");
    bubble.className = "scb-bubble";
    bubble.setAttribute("dir", "auto");
    bubble.append(...this.content(MessageRenderer.clip(text), role));
    stack.appendChild(bubble);
    const safe = images.slice(0, MAX_IMAGES).filter((i) => this.safeUrl(i.url) !== null);
    if (safe.length > 0) stack.appendChild(this.renderImages(safe));
    row.appendChild(stack);
    return row;
  }

  private static clip(text: string): string {
    const chars = String(text);
    return chars.length > MAX_TEXT_CHARS ? `${chars.slice(0, MAX_TEXT_CHARS)}…` : chars;
  }

  // Reply text with its diagram blocks pulled out. Only bot replies get
  // diagrams; everything else, and anything past the cap, stays text.
  content(text: string, role: Role = "bot"): Node[] {
    if (role !== "bot") return this.linkify(text);
    const nodes: Node[] = [];
    let last = 0;
    let count = 0;
    for (const match of text.matchAll(DIAGRAM_FENCE)) {
      if (count >= MAX_DIAGRAMS) break;
      count += 1;
      const start = match.index ?? 0;
      nodes.push(...this.linkify(text.slice(last, start).replace(/\n+$/, "")));
      nodes.push(this.diagram(match[1] ?? ""));
      last = start + match[0].length;
    }
    nodes.push(...this.linkify(count > 0 ? text.slice(last).replace(/^\n+/, "") : text));
    return nodes;
  }

  // The source shows as a code block straight away; the renderer swaps in the
  // drawing when (and only when) it is safe and succeeds.
  private diagram(source: string): HTMLElement {
    const figure = this.doc.createElement("figure");
    figure.className = "scb-diagram";
    figure.dataset.state = "text";
    const pre = this.doc.createElement("pre");
    pre.className = "scb-code";
    const code = this.doc.createElement("code");
    code.textContent = source;
    pre.appendChild(code);
    figure.appendChild(pre);
    this.diagrams?.draw(figure, source);
    return figure;
  }

  // Turns bare https URLs into links. Everything else stays plain text.
  linkify(text: string): Node[] {
    const nodes: Node[] = [];
    let last = 0;
    for (const match of text.matchAll(URL_PATTERN)) {
      const start = match.index ?? 0;
      const raw = match[0].replace(TRAILING_PUNCTUATION, "");
      const href = MessageRenderer.parseHttps(raw);
      if (!href) continue;
      if (start > last) nodes.push(this.doc.createTextNode(text.slice(last, start)));
      const a = this.doc.createElement("a");
      a.href = href;
      a.textContent = raw;
      a.target = "_blank";
      a.rel = "noopener noreferrer nofollow";
      nodes.push(a);
      last = start + raw.length;
    }
    if (last < text.length) nodes.push(this.doc.createTextNode(text.slice(last)));
    return nodes;
  }

  private static parseHttps(value: string): string | null {
    try {
      const url = new URL(value);
      return url.protocol === "https:" && url.hostname !== "" ? url.href : null;
    } catch {
      return null;
    }
  }

  // Image and logo URLs must be served from the chat origin itself.
  safeUrl(value: string): string | null {
    try {
      const url = new URL(value, this.pageOrigin || undefined);
      if (this.pageOrigin !== "" && url.origin === this.pageOrigin) return url.href;
    } catch {
      // not a URL
    }
    return null;
  }

  private renderImages(images: readonly ReplyImage[]): HTMLElement {
    const wrap = this.doc.createElement("div");
    wrap.className = "scb-images";
    for (const image of images) {
      const src = this.safeUrl(image.url);
      if (!src) continue;
      const figure = this.doc.createElement("figure");
      figure.className = "scb-card";
      const button = this.doc.createElement("button");
      button.type = "button";
      button.className = "scb-thumb";
      const label = image.caption ?? "Image";
      button.setAttribute("aria-label", `Enlarge image: ${label}`);
      const img = this.doc.createElement("img");
      img.src = src;
      img.alt = label;
      img.loading = "lazy";
      img.referrerPolicy = "no-referrer";
      button.appendChild(img);
      button.addEventListener("click", () => this.onEnlarge({ url: src, caption: image.caption }));
      figure.appendChild(button);
      if (image.caption) {
        const cap = this.doc.createElement("figcaption");
        cap.textContent = image.caption;
        figure.appendChild(cap);
      }
      wrap.appendChild(figure);
    }
    return wrap;
  }
}
