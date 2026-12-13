import type { ChatApi } from "./ChatApi";
import type { ChatPanel, NoticeAction, NoticeTone, PanelEvents } from "./ChatPanel";
import type { HostBridge } from "./HostBridge";
import type { SessionManager } from "./SessionManager";
import { type TurnstileGate, TurnstileError } from "./TurnstileGate";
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
// A reply still pending after this long gets a calm "still working" line.
const SLOW_AFTER_MS = 8000;
// How long to wait between tries while a message waits for the connection.
const RETRY_STEPS_S = [5, 10, 20, 30];
// A paused chat opens again by itself after the server's wait, if the wait is
// no longer than this; a longer one needs a reload. It also keeps the delay
// far below the 24.8-day limit past which setTimeout fires at once.
const MAX_PAUSE_TIMER_S = 7 * 24 * 3600;

export interface Timers {
  set(fn: () => void, ms: number): unknown;
  clear?(handle: unknown): void;
}

// Whether the browser thinks it is online, and word of when it comes back.
export interface Connectivity {
  online(): boolean;
  onOnline(fn: () => void): void;
}

export function browserConnectivity(win: Window | null = typeof window === "undefined" ? null : window): Connectivity {
  return {
    online: () => win?.navigator?.onLine !== false,
    onOnline: (fn) => win?.addEventListener("online", fn),
  };
}

// "in 7 seconds", "in about 5 minutes", "in about 2 hours".
export function inTime(seconds: number): string {
  const s = Math.max(1, Math.round(seconds));
  if (s < 90) return `in ${s} second${s === 1 ? "" : "s"}`;
  const minutes = Math.round(s / 60);
  if (minutes < 90) return `in about ${minutes} minutes`;
  const hours = Math.round(minutes / 60);
  return `in about ${hours} hour${hours === 1 ? "" : "s"}`;
}

// A longer wait in plain words, for a paused chat: "in about 20 minutes",
// "in about an hour", "in about 5 hours", "in about 3 days".
export function waitText(seconds: number): string {
  const s = Math.max(1, Math.round(seconds));
  if (s < 3600) return inTime(s);
  const hours = Math.round(s / 3600);
  if (hours < 36) return hours === 1 ? "in about an hour" : `in about ${hours} hours`;
  return `in about ${Math.round(hours / 24)} days`;
}

const MESSAGES = {
  warning: "Please keep your questions about this product. Repeated misuse may block this chat.",
  // retry_after_s from the server; null when the pause has no set end.
  paused: (seconds: number | null) =>
    `Chat is paused for this connection. You can try again ${seconds === null ? "later" : waitText(seconds)}.`,
  pausedReference: "If you think this is a mistake, contact the site owner and quote this reference:",
  unavailable: "The assistant is unavailable right now. Your message was not lost.",
  unknown: "Something went wrong on our side. Your message was not lost.",
  badRequest: "That message could not be sent. Please rephrase it and try again.",
  expired: "Your session expired and could not be renewed. Your message was not lost.",
  verifyFailed: "We could not confirm you are human. A privacy setting or content blocker may have stopped the check.",
  verifyUnavailable: "The human check could not load. A content blocker or a weak connection may have stopped it.",
  reload: "This chat session has expired. Please reload the page.",
  verifying: "Checking that you are human…",
  reconnecting: "Reconnecting…",
  slow: "This is taking longer than usual. Still working on your answer.",
  offline: "You are offline. Your message will be sent when the connection is back.",
  unreachable: (seconds: number) => `We could not reach the assistant. Trying again ${inTime(seconds)}.`,
  offlineIdle: "You are offline. The chat will connect when the connection is back.",
  tooFast: (seconds: number) => `You are sending messages faster than this chat allows. You can send again ${inTime(seconds)}.`,
  sendAgainReady: "You can send messages again.",
  tryAgain: "Try again",
  tryNow: "Try now",
  sendAgain: "Send again",
};

// The chat logic: verification, sending, retries and error handling.
//
// The page ticket that verification needs only lives so long. When it has
// run out, the widget reloads its own page in place to get a fresh one; the
// transcript and an unsent message carry over through sessionStorage. A page
// that came up from such a reload never reloads again before it has verified,
// so a ticket that is refused right away ends in the "please reload" message
// instead of a loop.
//
// When something goes wrong the visitor is told what happened and what comes
// next, and the message they sent always stays in the conversation:
// - a slow answer gets a calm line after about 8 seconds;
// - a message that cannot reach the server (or is sent offline) waits and
//   goes out again on its own, when the browser is back online or after a
//   growing wait, or at once with "Try now";
// - a failed answer (an error, or a reply labelled "unavailable"), a failed
//   human check, a session that could not be renewed and any unexpected
//   error offer "Try again" with the same message;
// - an expired session is renewed quietly once before anything is said;
// - a rate limit says when the next message can go (Retry-After if given)
//   and offers "Send again" once the wait is over;
// - a blocked visitor is told plainly that chat is paused for this
//   connection, when to try again ("later" when the pause has no set end)
//   and the reference to quote to the site owner, if the server sent one.
//   Nothing more is sent, reopening the chat does not ask again, and a pause
//   with a set end lifts by itself once it is over.
export class ChatController {
  private panel: ChatPanel | null = null;
  private transcript: TranscriptEntry[] = [];
  private verification: Promise<void> | null = null;
  private sending = false;
  private cooldown = false;
  // The message being sent right now, if any.
  private pending: string | null = null;
  // A message waiting for the connection to come back.
  private queued: string | null = null;
  private retryTimer: unknown = null;
  // Tries made for the queued message so far; picks the next wait.
  private retries = 0;
  // Counts sends, so a late timer can tell whether its send is still running.
  private attemptId = 0;
  // The notice on screen that offers an action, if any.
  private notice: HTMLElement | null = null;
  // This page came up from a self-reload and has not verified since.
  private resumed = false;
  // A self-reload has been asked for; the page is about to go away.
  private reconnecting = false;
  // The server paused chat for this connection; nothing is sent until the
  // pause is over.
  private paused = false;

  constructor(
    private readonly config: ScbConfig,
    private readonly api: ChatApi,
    private readonly session: SessionManager,
    private readonly gate: TurnstileGate,
    private readonly bridge: HostBridge,
    private readonly timers: Timers = {
      set: (fn, ms) => setTimeout(fn, ms),
      clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
    },
    private readonly reload: () => void = () => window.location.reload(),
    private readonly net: Connectivity = browserConnectivity(),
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
    this.net.onOnline(() => this.backOnline());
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
    if (this.paused || this.sending || this.cooldown || this.queued !== null) return;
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
    await this.attempt(text);
  }

  // One try at an answer for a message that is already in the conversation.
  private async attempt(text: string): Promise<void> {
    this.dropNotice();
    this.sending = true;
    this.pending = text;
    this.refreshBusy();
    this.view.showTyping(true);
    const id = (this.attemptId += 1);
    const slow = this.timers.set(() => {
      if (this.sending && this.attemptId === id) this.view.setSlow(MESSAGES.slow);
    }, SLOW_AFTER_MS);
    try {
      // The browser already knows there is no connection: do not even try.
      if (!this.net.online()) throw new ApiError("unavailable", 0);
      const reply = await this.deliver(text);
      this.retries = 0;
      if (reply.label === "unavailable") this.providerDown(reply, text);
      else this.showReply(reply);
    } catch (error) {
      this.report(error, text);
    } finally {
      this.timers.clear?.(slow);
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
      await this.ensureSession(true);
    }
    try {
      return await this.sendOnce(text);
    } catch (error) {
      if (!(error instanceof ApiError) || error.code !== "reverify") throw error;
      // The session ended on the server: renew it quietly and try once more.
      this.session.clear();
      await this.ensureSession(true);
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

  // The server answered, but the model behind it could not: its reply is the
  // bot's own "unavailable" line. It is shown as a notice, not as an answer,
  // so the visitor can send the same message again.
  private providerDown(reply: ChatResponse, text: string): void {
    this.view.setWarning(reply.notice === "warning" ? MESSAGES.warning : null);
    const said = reply.reply.trim() === "" ? MESSAGES.unavailable : reply.reply;
    this.showNotice(said, "info", { label: MESSAGES.tryAgain, run: () => this.retry(text) });
  }

  private record(entry: TranscriptEntry): void {
    this.transcript.push(entry);
    this.session.saveTranscript(this.transcript);
  }

  // Verification runs once at a time and only when there is no live session.
  // A quiet one renews a session that ran out mid-conversation without the
  // "checking" line; Turnstile still shows itself if it needs the visitor.
  private ensureSession(quiet = false): Promise<void> {
    if (this.session.current()) return Promise.resolve();
    if (!this.verification) {
      this.verification = this.verify(quiet).finally(() => {
        this.verification = null;
        this.view.setStatus(this.reconnecting ? MESSAGES.reconnecting : null);
        this.view.turnstileContainer().replaceChildren();
        this.refreshBusy();
      });
      this.refreshBusy();
    }
    return this.verification;
  }

  private async verify(quiet: boolean): Promise<void> {
    if (!quiet) this.view.setStatus(MESSAGES.verifying);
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
    // A paused visitor is refused again; reopening the chat must not ask.
    if (this.paused || this.session.current() || this.verification) return;
    if (!this.net.online()) {
      this.showNotice(MESSAGES.offlineIdle, "warn", null);
      return;
    }
    try {
      await this.ensureSession();
      this.dropNotice();
    } catch (error) {
      this.report(error, null);
    }
  }

  private refreshBusy(): void {
    this.view.setBusy(
      this.sending || this.cooldown || this.reconnecting || this.queued !== null || this.verification !== null,
    );
  }

  // `text` is the message that failed, or null when only verifying.
  private report(error: unknown, text: string | null): void {
    // The page is reloading; anything said now would only flash by.
    if (this.reconnecting) return;
    const again: NoticeAction = { label: MESSAGES.tryAgain, run: () => this.retry(text) };
    if (error instanceof TurnstileError) {
      // The human check could not finish: offer the same message again.
      const say = error.reason === "unavailable" ? MESSAGES.verifyUnavailable : MESSAGES.verifyFailed;
      this.showNotice(say, "info", again);
      return;
    }
    if (!(error instanceof ApiError)) {
      this.showNotice(MESSAGES.unknown, "info", again);
      return;
    }
    switch (error.code) {
      case "slow_down":
        this.startCooldown(error.retryAfter, text);
        break;
      case "blocked":
        this.pause(error.retryAfter, error.reference);
        break;
      case "bad_request":
        this.view.addMessage("system", MESSAGES.badRequest);
        break;
      case "reverify":
        // Already renewed once for this message; the next try starts afresh.
        this.showNotice(MESSAGES.expired, "info", again);
        break;
      case "unavailable":
        if (error.detail) this.view.addMessage("system", error.detail);
        else if (error.status === 0) this.waitForConnection(text);
        else this.showNotice(MESSAGES.unavailable, "info", again);
        break;
      default:
        this.showNotice(MESSAGES.unknown, "info", again);
    }
  }

  // Chat is paused for this connection: say so once, stop anything waiting to
  // go out, and lock the input. When the pause has a set end the chat opens
  // again by itself once it is over.
  private pause(retryAfter: number | null, reference: string | null): void {
    // Replaces any notice offering an action: nothing can be sent now.
    this.dropNotice();
    this.cancelRetry();
    this.queued = null;
    this.paused = true;
    this.refreshBusy();
    this.view.addPausedNotice(MESSAGES.paused(retryAfter), reference, MESSAGES.pausedReference);
    this.view.setBlocked(true);
    if (retryAfter === null || retryAfter > MAX_PAUSE_TIMER_S) return;
    this.timers.set(() => this.resume(), Math.max(1, retryAfter) * 1000);
  }

  private resume(): void {
    if (!this.paused) return;
    this.paused = false;
    this.view.setBlocked(false);
    this.showNotice(MESSAGES.sendAgainReady, "info", null);
    this.refreshBusy();
  }

  // Sends the failed message again, or just verifies when there was none.
  private retry(text: string | null): void {
    if (this.paused || this.sending || this.reconnecting) return;
    if (text === null) {
      this.dropNotice();
      void this.verifyQuietly();
    } else {
      void this.attempt(text);
    }
  }

  // The server could not be reached. The message stays in the conversation
  // and goes out again by itself: when the browser says it is back online,
  // after a growing wait, or when the visitor presses "Try now".
  private waitForConnection(text: string | null): void {
    if (text === null) {
      this.showNotice(MESSAGES.offlineIdle, "warn", { label: MESSAGES.tryNow, run: () => this.retry(null) });
      return;
    }
    const wait = RETRY_STEPS_S[Math.min(this.retries, RETRY_STEPS_S.length - 1)] ?? 30;
    this.retries += 1;
    this.queued = text;
    this.refreshBusy();
    const say = this.net.online() ? MESSAGES.unreachable(wait) : MESSAGES.offline;
    this.showNotice(say, "warn", { label: MESSAGES.tryNow, run: () => this.flushQueue() });
    this.cancelRetry();
    this.retryTimer = this.timers.set(() => {
      this.retryTimer = null;
      this.flushQueue();
    }, wait * 1000);
  }

  private backOnline(): void {
    if (this.paused) return;
    if (this.queued !== null) this.flushQueue();
    else if (this.notice && !this.session.current() && this.view.isOpen()) this.retry(null);
  }

  private flushQueue(): void {
    const text = this.queued;
    if (text === null || this.paused || this.sending || this.reconnecting) return;
    this.queued = null;
    this.cancelRetry();
    void this.attempt(text);
  }

  private cancelRetry(): void {
    if (this.retryTimer !== null) this.timers.clear?.(this.retryTimer);
    this.retryTimer = null;
  }

  // One notice with an action at a time; a newer one replaces it.
  private showNotice(text: string, tone: NoticeTone, action: NoticeAction | null): void {
    this.dropNotice();
    this.notice = this.view.addNotice(text, tone, action);
  }

  private dropNotice(): void {
    this.notice?.remove();
    this.notice = null;
  }

  // Sending waits out the server's Retry-After (or a default). The message
  // that was refused stays in the conversation; once the wait is over it can
  // go out again with "Send again".
  private startCooldown(retryAfter: number | null, text: string | null): void {
    const wait = Math.min(Math.max(retryAfter ?? DEFAULT_WAIT_S, 1), MAX_WAIT_S);
    this.dropNotice();
    this.view.addMessage("system", MESSAGES.tooFast(wait));
    this.cooldown = true;
    this.refreshBusy();
    this.timers.set(() => {
      this.cooldown = false;
      this.refreshBusy();
      if (text !== null && !this.paused && !this.sending && this.queued === null) {
        this.showNotice(MESSAGES.sendAgainReady, "info", { label: MESSAGES.sendAgain, run: () => this.retry(text) });
      }
    }, wait * 1000);
  }
}
