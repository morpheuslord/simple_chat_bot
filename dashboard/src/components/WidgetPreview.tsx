import { useEffect, useRef } from "react";
import { Segmented } from "./ui";
import { WidgetBridge, WidgetStage, type PreviewContent, type PreviewView } from "../lib/widgetStage";

const STATES = [
  { value: "launcher", label: "Launcher" },
  { value: "teaser", label: "Teaser" },
  { value: "open", label: "Open" },
] as const;
const SCHEMES = [
  { value: "auto", label: "Auto" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
] as const;
const DEVICES = [
  { value: "desktop", label: "Desktop" },
  { value: "mobile", label: "Mobile" },
] as const;
const CHATS = [
  { value: "empty", label: "First visit" },
  { value: "sample", label: "Conversation" },
] as const;

/**
 * Live preview of the chat widget: the real widget code, redrawn on every change to the draft.
 * The view (state, scheme, device, conversation) is controlled by the editor, so focusing a
 * field can switch to the state that shows it; the buttons here change it by hand.
 */
export function WidgetPreview({ content, view, onViewChange }: { content: PreviewContent; view: PreviewView; onViewChange: (view: PreviewView) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const page = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const stage = useRef<WidgetStage | null>(null);
  // The stage reports state changes made inside the preview (opening the launcher, closing the panel).
  const latest = useRef({ view, onViewChange });
  useEffect(() => {
    latest.current = { view, onViewChange };
  });

  useEffect(() => {
    if (!box.current || !page.current || !frame.current) return;
    const s = new WidgetStage(box.current, page.current, frame.current, (state) => latest.current.onViewChange({ ...latest.current.view, state }));
    stage.current = s;
    const target = box.current;
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(() => s.fit(target.clientWidth)) : null;
    observer?.observe(target);
    s.fit(target.clientWidth);
    return () => {
      observer?.disconnect();
      s.destroy();
      stage.current = null;
    };
  }, []);

  useEffect(() => {
    stage.current?.show(content, view);
  }, [content, view]);

  const set = (change: Partial<PreviewView>) => onViewChange({ ...view, ...change });
  const look = content.look;
  const notes: string[] = [];
  if (view.state === "teaser" && !WidgetStage.hasTeaser(look)) notes.push("No teaser text yet. Add one under Launcher to see it here.");
  else if (view.state === "teaser" && look.launcher.teaser_delay_s === 0) notes.push("Shown here at once. On your site the teaser stays off until its delay is above 0 seconds.");
  if (look.theme !== "auto" && view.scheme !== "auto" && view.scheme !== look.theme) notes.push(`The bot always uses its ${look.theme} theme, so the scheme switch has no effect.`);
  if (view.device === "mobile" && view.state === "open") notes.push("Phones get the full-screen chat.");

  return (
    <div className="wp" data-state={view.state} data-device={view.device} data-chat={view.chat} data-scheme={WidgetBridge.theme(look, view.scheme)}>
      <div className="wp-head">
        <h2>Live preview</h2>
        <span className="hint">Updates as you type</span>
      </div>
      <div className="wp-controls">
        <Segmented label="Preview state" options={[...STATES]} value={view.state} onChange={(state) => set({ state })} />
        <Segmented label="Colour scheme" options={[...SCHEMES]} value={view.scheme} onChange={(scheme) => set({ scheme })} />
        <Segmented label="Device" options={[...DEVICES]} value={view.device} onChange={(device) => set({ device })} />
        <Segmented label="Conversation" options={[...CHATS]} value={view.chat} onChange={(chat) => set({ chat })} />
      </div>
      <div className="wp-box" ref={box}>
        <div className="wp-page" ref={page}>
          <div className="wp-skeleton" aria-hidden="true">
            <span />
            <span />
            <span />
          </div>
          <iframe ref={frame} className="wp-frame" title="Chat widget preview" />
        </div>
      </div>
      {notes.map((n) => (
        <p key={n} className="hint wp-note">
          {n}
        </p>
      ))}
    </div>
  );
}
