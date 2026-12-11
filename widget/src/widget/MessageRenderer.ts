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
// Light Markdown, bot replies only: how deep emphasis may nest, and the
// block-level line shapes.
const MAX_INLINE_DEPTH = 4;
const HEADING = /^\s{0,3}#{1,6}\s+(.*)$/;
const BULLET = /^\s*[-*+]\s+(.*)$/;
const NUMBERED = /^\s*\d{1,9}[.)]\s+(.*)$/;
const MD_LINK = /\[([^\]\n]*)\]\(([^()\s]*(?:\([^()\s]*\)[^()\s]*)*)\)/y;
const WORD_CHAR = /[\p{L}\p{N}]/u;
// A link target must stay inside this class (same as URL_PATTERN) before it
// is parsed: no quotes, backticks, angle brackets or white space.
const SAFE_HREF = /^https:\/\/[^\s<>"'`]+$/;
// Emphasis lookups allowed per block. Normal replies use a handful; the cap
// keeps hostile runs of unmatched markers linear.
const EMPHASIS_BUDGET = 4000;

interface InlineBudget {
  left: number;
  blank: boolean;
}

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
      nodes.push(...this.blocks(text.slice(last, start)));
      nodes.push(this.diagram(match[1] ?? ""));
      last = start + match[0].length;
    }
    nodes.push(...this.blocks(count > 0 ? text.slice(last) : text));
    return nodes;
  }

  // Paragraphs, lists and headings. Blank lines split paragraphs; single line
  // breaks stay (the bubble keeps white space). Headings become bold text,
  // since a chat bubble has no room for big titles.
  private blocks(text: string): Node[] {
    const out: Node[] = [];
    let para: string[] = [];
    let list: HTMLElement | null = null;
    let listTag = "";
    const endPara = (): void => {
      const joined = para.join("\n").trim();
      para = [];
      if (joined === "") return;
      const p = this.doc.createElement("p");
      p.append(...this.inline(joined, 0, false));
      out.push(p);
    };
    for (const line of text.split(/\r?\n/)) {
      if (line.trim() === "") {
        endPara();
        list = null;
        continue;
      }
      const heading = HEADING.exec(line);
      const bullet = heading ? null : BULLET.exec(line);
      const numbered = heading || bullet ? null : NUMBERED.exec(line);
      const item = bullet ?? numbered;
      if (heading) {
        endPara();
        list = null;
        const p = this.doc.createElement("p");
        const strong = this.doc.createElement("strong");
        strong.append(...this.inline((heading[1] ?? "").trim(), 1, false));
        p.appendChild(strong);
        out.push(p);
      } else if (item) {
        endPara();
        const tag = bullet ? "ul" : "ol";
        if (!list || listTag !== tag) {
          list = this.doc.createElement(tag);
          listTag = tag;
          out.push(list);
        }
        const li = this.doc.createElement("li");
        li.append(...this.inline((item[1] ?? "").trim(), 0, false));
        list.appendChild(li);
      } else {
        list = null;
        para.push(line);
      }
    }
    endPara();
    return out;
  }

  // **bold**, __bold__, *italic*, _italic_, `code`, [label](https://...) and
  // bare https URLs. A marker with no partner stays literal text.
  private inline(
    text: string,
    depth: number,
    inLink: boolean,
    budget: InlineBudget = { left: EMPHASIS_BUDGET, blank: text.includes("\n\n") },
  ): Node[] {
    const nodes: Node[] = [];
    let plain = "";
    const flush = (): void => {
      // Never linkify inside a link label: that would nest <a> elements.
      if (plain !== "") nodes.push(...(inLink ? [this.doc.createTextNode(plain)] : this.linkify(plain)));
      plain = "";
    };
    let i = 0;
    while (i < text.length) {
      const ch = text.charAt(i);
      if (text.startsWith("https://", i)) {
        const end = this.urlEnd(text, i);
        plain += text.slice(i, end);
        // Keep the whole URL in one plain run so linkify sees it intact.
        i = end;
        continue;
      }
      if (ch === "`") {
        let run = 1;
        while (text.charAt(i + run) === "`") run += 1;
        // A fence (3+ ticks) that is not a drawn diagram stays literal.
        if (run >= 3) {
          plain += text.slice(i, i + run);
          i += run;
          continue;
        }
        const close = text.indexOf("`", i + 1);
        if (run === 1 && close > i + 1) {
          flush();
          const code = this.doc.createElement("code");
          code.textContent = text.slice(i + 1, close);
          nodes.push(code);
          i = close + 1;
          continue;
        }
      } else if (ch === "[") {
        MD_LINK.lastIndex = i;
        const m = MD_LINK.exec(text);
        if (m) {
          flush();
          const label = m[1] ?? "";
          const target = m[2] ?? "";
          const href = inLink || !SAFE_HREF.test(target) ? null : MessageRenderer.parseHttps(target);
          if (href && label.trim() !== "") {
            const a = this.doc.createElement("a");
            a.href = href;
            a.target = "_blank";
            a.rel = "noopener noreferrer nofollow";
            a.append(...this.inline(label, depth + 1, true, budget));
            nodes.push(a);
          } else {
            // Relative, http:, javascript:, userinfo and other targets:
            // the label as plain text, never linkified.
            nodes.push(...this.inline(label, depth + 1, true, budget));
          }
          i = MD_LINK.lastIndex;
          continue;
        }
      } else if (ch === "*" || ch === "_") {
        const double = text.charAt(i + 1) === ch;
        const marker = double ? ch + ch : ch;
        const from = i + marker.length;
        const close = depth < MAX_INLINE_DEPTH ? this.closer(text, marker, from, budget) : -1;
        if (close > 0) {
          flush();
          const el = this.doc.createElement(double ? "strong" : "em");
          el.append(...this.inline(text.slice(from, close), depth + 1, inLink, budget));
          nodes.push(el);
          i = close + marker.length;
          continue;
        }
        // No partner: the marker stays literal.
        plain += marker;
        i += marker.length;
        continue;
      }
      plain += ch;
      i += 1;
    }
    flush();
    return nodes;
  }

  // Where a URL that starts at `start` ends, using the same rule as linkify.
  private urlEnd(text: string, start: number): number {
    const m = /[^\s<>"'`*]*/y;
    m.lastIndex = start;
    const hit = m.exec(text);
    return start + (hit ? hit[0].length : 0);
  }

  // The closing marker for an emphasis run: non-empty, not padded with
  // spaces, and for underscores not glued to a word (snake_case stays put).
  private closer(text: string, marker: string, from: number, budget: InlineBudget): number {
    const ch = marker.charAt(0);
    if (budget.left <= 0) return -1;
    if (ch === "_" && from > marker.length && WORD_CHAR.test(text.charAt(from - marker.length - 1))) return -1;
    // An opener followed by a space (or nothing) can never be tight.
    const first = text.charAt(from);
    if (first === "" || /\s/.test(first)) return -1;
    const blank = budget.blank ? text.indexOf("\n\n", from) : -1;
    let at = text.indexOf(marker, from);
    while (at !== -1) {
      if (budget.left <= 0) return -1;
      budget.left -= 1;
      const after = text.charAt(at + marker.length);
      const tight = at > from && !/\s/.test(text.charAt(at - 1));
      const doubled = marker.length === 1 && (after === ch || text.charAt(at - 1) === ch);
      const glued = ch === "_" && after !== "" && WORD_CHAR.test(after);
      if (tight && !doubled && !glued) return at;
      if (blank !== -1 && blank + 2 <= at) return -1;
      at = text.indexOf(marker, at + 1);
    }
    return -1;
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
      if (url.protocol !== "https:" || url.hostname === "") return null;
      // Userinfo hides the real host (https://good.com'@evil.com/): refuse it,
      // and any "@" before the path in the original text.
      if (url.username !== "" || url.password !== "") return null;
      const authority = /^https:\/\/([^/?#]*)/i.exec(value.trim())?.[1] ?? "";
      if (authority.includes("@") || authority.includes("\\")) return null;
      return url.href;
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
