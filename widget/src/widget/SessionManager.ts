import type { ReplyImage, SessionState, TranscriptEntry, VerifyResponse } from "./types";

const MAX_TRANSCRIPT = 40;
const MAX_ENTRY_CHARS = 4000;

// Keeps the session and a short transcript in sessionStorage so the chat
// carries on when the visitor moves between pages of the host site.
export class SessionManager {
  private state: SessionState | null = null;

  constructor(
    private readonly botId: string,
    private readonly storage: Storage | null = SessionManager.defaultStorage(),
    private readonly now: () => number = () => Date.now(),
  ) {}

  private static defaultStorage(): Storage | null {
    try {
      return window.sessionStorage;
    } catch {
      return null;
    }
  }

  private get sessionKey(): string {
    return `scb:session:${this.botId}`;
  }

  private get transcriptKey(): string {
    return `scb:log:${this.botId}`;
  }

  // Returns the live session, loading from storage on first use.
  current(): SessionState | null {
    if (!this.state) this.state = this.read();
    if (this.state && this.state.expires_at <= this.now()) {
      this.clear();
      return null;
    }
    return this.state;
  }

  start(verified: VerifyResponse): SessionState {
    this.state = {
      session_key: verified.session_key,
      seq: 0,
      expires_at: this.now() + Math.max(0, verified.expires_in) * 1000,
      messages_left: verified.messages_left,
    };
    this.write();
    return this.state;
  }

  // Reserves the next X-Seq value and saves it before the request is sent.
  nextSeq(): number {
    const state = this.current();
    if (!state) throw new Error("no session");
    state.seq += 1;
    this.write();
    return state.seq;
  }

  setMessagesLeft(count: number): void {
    const state = this.current();
    if (!state) return;
    state.messages_left = Math.max(0, count);
    this.write();
  }

  clear(): void {
    this.state = null;
    this.remove(this.sessionKey);
  }

  loadTranscript(): TranscriptEntry[] {
    const raw = this.get(this.transcriptKey);
    if (!raw) return [];
    try {
      const data: unknown = JSON.parse(raw);
      if (!Array.isArray(data)) return [];
      return data.filter(SessionManager.isEntry).slice(-MAX_TRANSCRIPT);
    } catch {
      return [];
    }
  }

  saveTranscript(entries: readonly TranscriptEntry[]): void {
    const trimmed = entries.slice(-MAX_TRANSCRIPT).map((e) => ({
      ...e,
      text: e.text.slice(0, MAX_ENTRY_CHARS),
    }));
    this.set(this.transcriptKey, JSON.stringify(trimmed));
  }

  private static isEntry(value: unknown): value is TranscriptEntry {
    if (typeof value !== "object" || value === null) return false;
    const e = value as { role?: unknown; text?: unknown; images?: unknown };
    if (e.role !== "user" && e.role !== "bot" && e.role !== "system") return false;
    if (typeof e.text !== "string") return false;
    if (e.images === undefined) return true;
    return Array.isArray(e.images) && e.images.every(SessionManager.isImage);
  }

  private static isImage(value: unknown): value is ReplyImage {
    if (typeof value !== "object" || value === null) return false;
    const i = value as { url?: unknown; caption?: unknown };
    return typeof i.url === "string" && (i.caption === null || typeof i.caption === "string");
  }

  private read(): SessionState | null {
    const raw = this.get(this.sessionKey);
    if (!raw) return null;
    try {
      const d = JSON.parse(raw) as Partial<SessionState> | null;
      if (
        d &&
        typeof d.session_key === "string" &&
        d.session_key !== "" &&
        Number.isInteger(d.seq) &&
        Number.isFinite(d.expires_at) &&
        Number.isFinite(d.messages_left)
      ) {
        return d as SessionState;
      }
    } catch {
      // fall through to cleanup
    }
    this.remove(this.sessionKey);
    return null;
  }

  private write(): void {
    if (this.state) this.set(this.sessionKey, JSON.stringify(this.state));
  }

  private get(key: string): string | null {
    try {
      return this.storage?.getItem(key) ?? null;
    } catch {
      return null;
    }
  }

  private set(key: string, value: string): void {
    try {
      this.storage?.setItem(key, value);
    } catch {
      // storage full or blocked: the chat still works for this page
    }
  }

  private remove(key: string): void {
    try {
      this.storage?.removeItem(key);
    } catch {
      // ignore
    }
  }
}
