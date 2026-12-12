// The Margin mark: a speech bubble with a footnote dot on its corner, for the
// numbered sources the bot cites. The widget draws the solid mark (the bubble
// filled, no text lines or digit) as its default launcher and header icon,
// whenever the bot has no icon or logo of its own.
//
// It is built with DOM APIs only. The colours come from the stylesheet through
// three custom properties, so every place that shows the mark can pick the
// pair that reads on its own background:
//   --scb-mark-ink  the bubble
//   --scb-mark-dot  the footnote dot
//   --scb-mark-gap  a thin ring around the dot in the background colour, so
//                   the dot stays apart from the bubble whatever the colours.

const SVG_NS = "http://www.w3.org/2000/svg";

// Drawn on a 64x64 grid, as in the brand sheet.
export const MARK_BUBBLE = "M10 14a8 8 0 0 1 8-8h22a8 8 0 0 1 8 8v20a8 8 0 0 1-8 8H24l-10 9v-9.6A8 8 0 0 1 10 34z";
export const MARK_DOT = { cx: 50, cy: 12, r: 9 } as const;
// Cropped to the drawing (x 10-59, y 3-51) and centred, so the mark fills the
// box it is given instead of floating in the 64x64 grid's margins.
export const MARK_VIEWBOX = "7.5 0 54 54";

// The solid mark as an inline SVG, hidden from assistive tech: whatever holds
// it carries the accessible name.
export function solidMark(doc: Document, className: string): SVGSVGElement {
  const svg = doc.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", MARK_VIEWBOX);
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.setAttribute("class", `${className} scb-mark`.trim());
  const bubble = doc.createElementNS(SVG_NS, "path");
  bubble.setAttribute("d", MARK_BUBBLE);
  bubble.setAttribute("class", "scb-mark-bubble");
  const dot = doc.createElementNS(SVG_NS, "circle");
  dot.setAttribute("cx", String(MARK_DOT.cx));
  dot.setAttribute("cy", String(MARK_DOT.cy));
  dot.setAttribute("r", String(MARK_DOT.r));
  dot.setAttribute("class", "scb-mark-dot");
  svg.append(bubble, dot);
  return svg;
}
