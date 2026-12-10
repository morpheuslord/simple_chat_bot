import type { ChatApi } from "./ChatApi";
import type { ChatPanel, PanelEvents } from "./ChatPanel";
import type { HostBridge } from "./HostBridge";
import type { SessionManager } from "./SessionManager";
import type { TurnstileGate } from "./TurnstileGate";
import {
  ApiError,
  type ChatResponse,
  type FrameLayout,
  type ReplyImage,
  type ScbConfig,
  type TranscriptEntry,
} from "./types";

const DEFAULT_WAIT_S = 30;
const MAX_WAIT_S = 300;

export interface Timers {
  set(fn: () => void, ms: number): unknown;
}

const MESSAGES = {
  warning: "Please keep your questions about this product. Repeated misuse may block this chat.",
  blocked: "This chat is not available to you right now.",
  unavailable: "The assistant is unavailable right now. Please try again later.",
  badRequest: "That message could not be sent. Please rephrase it and try again.",
  expired: "Your session expired. Please send your message again.",
  verifyFailed: "We could not confirm you are human. Please try again.",
  reload: "This chat session has expired. Please reload the page.",
  verifying: "Checking that you are human…",
  reconnecting: "Reconnecting…",
};

// The chat logic: verification, sending, retries and error handling.
//
// The page ticket that verification needs only lives so long. When it has
// run out, the widget reloads its own page in place to get a fresh one; the
// transcript and an unsent message carry over through sessionStorage. A page
// that came up from such a reload never reloads again before it has verified,
// so a ticket that is refused right away ends in the "please reload" message
// instead of a loop.
export class ChatController {
  private panel: ChatPanel | null = null;
  private transcript: TranscriptEntry[] = [];
  private verification: Promise<void> | null = null;
  private sending = false;
  private cooldown = false;
  // The message being sent right now, if any.
  private pending: string | null = null;
  // This page came up from a self-reload and has not verified since.
  private resumed = false;
  // A self-reload has been asked for; the page is about to go away.
  private reconnecting = false;

  constructor(
    private readonly config: ScbConfig,
    private readonly api: ChatApi,
    private readonly session: SessionManager,
    private readonly gate: TurnstileGate,
    private readonly bridge: HostBridge,
    private readonly timers: Timers = { set: (fn, ms) => setTimeout(fn, ms) },
    private readonly reload: () => void = () => window.location.reload(),
  ) {}

  bind(panel: ChatPanel): void {
    this.panel = panel;
  }

  // The panel's callbacks, wired to this controller.
  panelEvents(): PanelEvents {
    return {
      onSend: (text) => void this.handleSend(text),
      onOpen: () => this.handleOpen(),
      onClose: () => this.handleClose(),
      onLayout: (frame) => this.handleLayout(frame),
      onTeaserDismiss: () => this.handleTeaserDismiss(),
    };
  }

  private get view(): ChatPanel {
    if (!this.panel) throw new Error("panel not bound");
    return this.panel;
  }

  // Shows the greeting and earlier messages; verifies at once if already open.
  // After a self-reload it reopens the chat and sends the message that was
  // waiting when the old page went away. A visitor who has not asked
  // anything yet gets the starter questions, and the teaser if it is due.
  start(): void {
    const greeting = this.config.messages.greeting;
    if (greeting) this.view.addMessage("bot", greeting);
    const note = this.session.takeReconnect();
    this.resumed = note !== null;
    this.transcript = this.session.current() || this.resumed ? this.session.loadTranscript() : [];
    for (const entry of this.transcript) this.view.addMessage(entry.role, entry.text, entry.images);
    const fresh = !this.transcript.some((entry) => entry.role === "user");
    if (fresh) this.view.offerStarters();
    if (this.resumed) this.view.open();
    if (fresh && !this.session.teaserSeen()) this.view.scheduleTeaser();
    if (note?.pending) void this.handleSend(note.pending);
    else if (this.view.isOpen()) void this.verifyQuietly();
  }

  handleOpen(): void {
    this.session.markTeaserSeen();
    this.bridge.post("scb:open");
    void this.verifyQuietly();
  }

  handleClose(): void {
    this.bridge.post("scb:close");
  }

  // The bubble frame needs a new size on the host page.
  handleLayout(frame: FrameLayout): void {
    this.bridge.post("scb:layout", frame);
  }

  handleTeaserDismiss(): void {
    this.session.markTeaserSeen();
  }

  toggle(): void {
    if (this.view.isOpen()) this.view.close();
    else this.view.open();
  }

  private chars(text: string): number {
    return Array.from(text).length;
  }

  async handleSend(raw: string): Promise<void> {
    if (this.sending || this.cooldown) return;
    const text = raw.trim();
    if (text === "") return;
    const max = this.config.max_message_chars;
    if (this.chars(text) > max) {
      this.view.setStatus(`Please keep your message under ${max} characters.`);
      return;
    }
    this.view.setStatus(null);
    this.view.clearInput();
    this.record({ role: "user", text });
    this.view.addMessage("user", text);
    this.sending = true;
    this.pending = text;
    this.refreshBusy();
    this.view.showTyping(true);
    try {
      const reply = await this.deliver(text);
      this.showReply(reply);
    } catch (error) {
      this.report(error);
    } finally {
      this.sending = false;
      this.pending = null;
      this.view.showTyping(false);
      this.refreshBusy();
      this.view.focusInput();
    }
  }

  private async deliver(text: string): Promise<ChatResponse> {
    await this.ensureSession();
    const state = this.session.current();
    if (state && state.messages_left <= 0) {
      this.session.clear();
      await this.ensureSession();
    }
    try {
      return await this.sendOnce(text);
    } catch (error) {
      if (!(error instanceof ApiError) || error.code !== "reverify") throw error;
      this.session.clear();
      await this.ensureSession();
      try {
        return await this.sendOnce(text);
      } catch (again) {
        if (again instanceof ApiError && again.code === "reverify") this.session.clear();
        throw again;
      }
    }
  }

  private async sendOnce(text: string): Promise<ChatResponse> {
    const state = this.session.current();
    if (!state) throw new ApiError("reverify", 401);
    const seq = this.session.nextSeq();
    const reply = await this.api.chat(state.session_key, seq, text);
    this.session.recordReply(reply.messages_left);
    return reply;
  }

  private showReply(reply: ChatResponse): void {
    const images: ReplyImage[] = reply.images;
    this.view.setWarning(reply.notice === "warning" ? MESSAGES.warning : null);
    this.record({ role: "bot", text: reply.reply, images });
    this.view.addMessage("bot", reply.reply, images);
  }

  private record(entry: TranscriptEntry): void {
    this.transcript.push(entry);
    this.session.saveTranscript(this.transcript);
  }

  // Verification runs once at a time and only when there is no live session.
  private ensureSession(): Promise<void> {
    if (this.session.current()) return Promise.resolve();
    if (!this.verification) {
      this.verification = this.verify().finally(() => {
        this.verification = null;
        this.view.setStatus(this.reconnecting ? MESSAGES.reconnecting : null);
        this.view.turnstileContainer().replaceChildren();
        this.refreshBusy();
      });
      this.refreshBusy();
    }
    return this.verification;
  }

  private async verify(): Promise<void> {
    this.view.setStatus(MESSAGES.verifying);
    this.refreshBusy();
    try {
      const challenge = await this.api.challenge(this.config.ticket);
      const token = await this.gate.solve(this.view.turnstileContainer(), challenge.nonce);
      this.session.start(await this.api.verify(challenge.challenge_id, token));
      this.resumed = false;
    } catch (error) {
      if (error instanceof ApiError && error.code === "reverify") {
        // The page ticket is stale, only a reload can fix it.
        if (this.reconnect()) throw error;
        throw new ApiError("unavailable", error.status, null, MESSAGES.reload);
      }
      throw error;
    }
  }

  // Reloads this page in place for a fresh ticket. The unsent message is
  // taken off the transcript and handed to the next page, which sends it.
  // Returns false when that cannot be done safely.
  private reconnect(): boolean {
    if (this.resumed || this.reconnecting) return this.reconnecting;
    if (!this.session.markReconnect(this.pending)) return false;
    const last = this.transcript.at(-1);
    if (this.pending !== null && last?.role === "user" && last.text === this.pending) {
      this.transcript.pop();
      this.session.saveTranscript(this.transcript);
    }
    this.reconnecting = true;
    this.view.setStatus(MESSAGES.reconnecting);
    this.refreshBusy();
    this.reload();
    return true;
  }

  private async verifyQuietly(): Promise<void> {
    if (this.session.current() || this.verification) return;
    try {
      await this.ensureSession();
    } catch (error) {
      this.report(error);
    }
  }

  private refreshBusy(): void {
    this.view.setBusy(this.sending || this.cooldown || this.reconnecting || this.verification !== null);
  }

  private report(error: unknown): void {
    // The page is reloading; anything said now would only flash by.
    if (this.reconnecting) return;
    if (!(error instanceof ApiError)) {
      this.view.addMessage("system", MESSAGES.verifyFailed);
      return;
    }
    switch (error.code) {
      case "slow_down":
        this.startCooldown(error.retryAfter);
        break;
      case "blocked":
        this.view.addMessage("system", MESSAGES.blocked);
        this.view.setBlocked(true);
        break;
      case "bad_request":
        this.view.addMessage("system", MESSAGES.badRequest);
        break;
      case "reverify":
        this.view.addMessage("system", MESSAGES.expired);
        break;
      default:
        this.view.addMessage("system", error.detail ?? MESSAGES.unavailable);
    }
  }

  private startCooldown(retryAfter: number | null): void {
    const wait = Math.min(Math.max(retryAfter ?? DEFAULT_WAIT_S, 1), MAX_WAIT_S);
    this.view.addMessage("system", `Too many messages. Please wait ${wait} seconds and try again.`);
    this.cooldown = true;
    this.refreshBusy();
    this.timers.set(() => {
      this.cooldown = false;
      this.refreshBusy();
    }, wait * 1000);
  }
}
