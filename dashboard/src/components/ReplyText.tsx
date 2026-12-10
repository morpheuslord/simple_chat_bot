/*
 * A bot reply drawn the way the chat widget draws it: plain text, linked
 * https URLs and ```mermaid diagrams, all through the widget's own
 * MessageRenderer, so the playground shows exactly what visitors would see.
 */
import { useEffect, useRef } from "react";
import { DiagramRenderer, type DiagramTheme } from "../../../widget/src/widget/DiagramRenderer";
import { MessageRenderer } from "../../../widget/src/widget/MessageRenderer";

/** The dashboard's colours, resolved to plain values mermaid can read. */
function dashboardTheme(host: HTMLElement): DiagramTheme {
  const doc = host.ownerDocument;
  const probe = doc.createElement("span");
  host.appendChild(probe);
  const resolve = (token: string, fallback: string): string => {
    probe.style.color = `var(${token}, ${fallback})`;
    return getComputedStyle(probe).color || fallback;
  };
  const theme: DiagramTheme = {
    dark: doc.defaultView?.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false,
    background: resolve("--surface", "#f9fafa"),
    node: resolve("--field-bg", "#ffffff"),
    text: resolve("--text", "#15191c"),
    border: resolve("--accent", "#0a7681"),
    line: resolve("--muted", "#58616a"),
    fontFamily: getComputedStyle(host).fontFamily || "system-ui, sans-serif",
  };
  probe.remove();
  return theme;
}

export function ReplyText({ text, className = "" }: { text: string; className?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const host = ref.current;
    if (!host) return;
    const doc = host.ownerDocument;
    const diagrams = new DiagramRenderer(doc, () => dashboardTheme(host));
    const renderer = new MessageRenderer(doc, doc.location?.origin ?? "", undefined, null, diagrams);
    host.replaceChildren(...renderer.content(text));
  }, [text]);
  return <div ref={ref} className={`pre-wrap reply-text ${className}`.trim()} />;
}
