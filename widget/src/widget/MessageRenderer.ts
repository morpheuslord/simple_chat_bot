import type { ReplyImage, Role } from "./types";

const MAX_TEXT_CHARS = 8000;
const MAX_IMAGES = 6;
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
    bubble.append(...this.linkify(MessageRenderer.clip(text)));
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
