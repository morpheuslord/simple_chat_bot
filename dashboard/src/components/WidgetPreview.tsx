import type { BotConfig } from "../api/types";

/** Static mock of the chat widget drawn from the bot's look settings. */
/** The bubble shows the bubble icon when set, else the default icon (like the real widget). */
export function WidgetPreview({ look, logoUrl, bubbleIconUrl, dark }: { look: BotConfig["look"]; logoUrl?: string | null; bubbleIconUrl?: string | null; dark?: boolean }) {
  const useDark = look.theme === "dark" || (look.theme === "auto" && !!dark);
  const bg = useDark ? "#14171d" : look.colors.background;
  const text = useDark ? "#e8eaf0" : look.colors.text;
  const accent = look.colors.accent;
  return (
    <div aria-label="Widget preview" role="group">
      <div className="preview-frame" style={{ background: bg, color: text }}>
        <div style={{ background: accent, color: "#fff", padding: "10px 12px", display: "flex", alignItems: "center", gap: 8 }}>
          {logoUrl && <img src={logoUrl} alt="" width={24} height={24} style={{ borderRadius: 4, objectFit: "cover" }} />}
          <strong>{look.title || "Chat"}</strong>
        </div>
        <div style={{ minHeight: 120 }}>
          <div className="bubble-msg" style={{ background: useDark ? "#232834" : "rgba(0,0,0,0.06)" }}>{look.greeting || "Hello!"}</div>
          <div className="bubble-msg" style={{ background: accent, color: "#fff", marginLeft: "auto" }}>How do I get started?</div>
        </div>
        <div style={{ padding: 8, borderTop: "1px solid rgba(128,128,128,0.3)" }}>
          <div style={{ padding: "6px 8px", border: "1px solid rgba(128,128,128,0.4)", borderRadius: 6, opacity: 0.7 }}>{look.placeholder || "Type a message"}</div>
          <div style={{ fontSize: 11, opacity: 0.7, marginTop: 4 }}>{look.privacy_notice}</div>
        </div>
      </div>
      <div style={{ display: "flex", justifyContent: look.bubble_position === "bottom-left" ? "flex-start" : "flex-end", marginTop: 8, maxWidth: 320 }}>
        <div style={{ width: 48, height: 48, borderRadius: "50%", background: accent, display: "grid", placeItems: "center", color: "#fff" }} aria-label="Chat bubble">
          {bubbleIconUrl ? <img src={bubbleIconUrl} alt="" width={28} height={28} style={{ borderRadius: "50%" }} /> : "\u{1F4AC}"}
        </div>
      </div>
    </div>
  );
}
