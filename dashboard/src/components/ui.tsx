import { useEffect, useId, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ApiError } from "../api/client";

/*
 * Dashboard building blocks. Styles live in styles.css; nothing here sets colours inline.
 * All text is rendered as React text nodes, so server strings are always escaped.
 *
 * Page frame
 *   BrandMark    the Margin mark: solid below 40px, outline with the footnote digit from 40px.
 *   BrandLockup  mark + "Simple Chat Bot" wordmark + optional tagline.
 *   PageHead     title, subtitle, actions on the right (filters, primary button).
 *   Card         a panel with an optional header row. A `.table-wrap` placed directly inside
 *                bleeds to the panel edges and gets a sticky header.
 *   Stat         one readout (label over a large tabular figure). Put several in
 *                <div className="readouts"> for the hairline-divided strip.
 *
 * Forms
 *   Field        label + hint/error around any control. Children is a function that gets
 *                { id, labelId, describedBy }: give `id` to a native input, or `labelledBy={labelId}`
 *                to a group control such as Segmented.
 *   TextField / AreaField / SelectField   Field with the native control built in.
 *   CheckField   checkbox with a label. Toggle is the same thing drawn as a switch (role="switch").
 *   Segmented    single choice from 2-6 short options (radio group, arrow keys move the choice).
 *   FormSection  heading + description + body, divided from the next one by a hairline.
 *                Goes two-column (text left, fields right) when it has the room.
 *   Stepper      step navigation for a multi-step form. Steps can be marked complete or error;
 *                pass onSelect to make them clickable. Arrow keys move between steps.
 *   SidePanelLayout   form on the left, sticky panel (preview) on the right; stacks when narrow.
 *
 * Overlays
 *   Drawer / Modal    dialog shells: Escape and backdrop close, focus is trapped and restored.
 *                     Optional `footer` gives a pinned action bar.
 *
 * Tables
 *   Plain <table> inside <div className="table-wrap">. Add className="matrix" for a grid of
 *   toggles (permissions): row headers use <th scope="row">, cells are centred, the first
 *   column sticks when scrolling sideways, and <tr className="matrix-group"> labels a block.
 */

const BUBBLE = "M10 14a8 8 0 0 1 8-8h22a8 8 0 0 1 8 8v20a8 8 0 0 1-8 8H24l-10 9v-9.6A8 8 0 0 1 10 34z";

/**
 * The Margin mark: a speech bubble with a footnote on its corner (the bot cites numbered sources).
 * Below 40px it is the solid mark; from 40px up it is the outline mark with its text lines and footnote digit.
 * Decorative, so hidden from screen readers; put the product name next to it in text.
 */
export function BrandMark({ size = 28, variant }: { size?: number; variant?: "solid" | "outline" }) {
  const outline = (variant ?? (size >= 40 ? "outline" : "solid")) === "outline";
  return (
    <svg className="brand-mark" width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" focusable="false" data-variant={outline ? "outline" : "solid"}>
      {outline ? (
        <>
          <path d={BUBBLE} fill="none" stroke="var(--ink)" strokeWidth="3.2" strokeLinejoin="round" />
          <path d="M19 19h16M19 27h10" fill="none" stroke="var(--ink)" strokeWidth="3.2" strokeLinecap="round" />
          <circle cx="50" cy="12" r="9" fill="var(--brand)" />
          <path d="M48 9.5l2.6-1.6V16" fill="none" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        </>
      ) : (
        <>
          <path d={BUBBLE} fill="var(--ink)" />
          <circle cx="50" cy="12" r="9" fill="var(--brand)" />
        </>
      )}
    </svg>
  );
}

/** Mark plus wordmark, as on the sign-in page and the sidebar. */
export function BrandLockup({ size = 28, tagline }: { size?: number; tagline?: string }) {
  return (
    <span className="brand-lockup">
      <BrandMark size={size} />
      <span className="brand-words">
        <span className="brand-name">Simple Chat Bot</span>
        {tagline && <span className="brand-sub">{tagline}</span>}
      </span>
    </span>
  );
}

export function PageHead({ title, subtitle, children }: { title: string; subtitle?: string; children?: ReactNode }) {
  return (
    <header className="page-head">
      <div className="page-title">
        <h1>{title}</h1>
        {subtitle && <p className="sub">{subtitle}</p>}
      </div>
      {children && <div className="actions">{children}</div>}
    </header>
  );
}

export function Card({ title, children, actions }: { title?: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="card">
      {(title || actions) && (
        <header className="card-head">
          {title && <h2>{title}</h2>}
          {actions && <div className="row">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

export type Tone = "ok" | "warn" | "bad" | "info" | "";

export function Stat({ label, value, hint, tone = "" }: { label: string; value: ReactNode; hint?: string; tone?: Tone }) {
  return (
    <div className="stat" data-tone={tone || undefined}>
      <div className="l">{label}</div>
      <div className="v">{value}</div>
      {hint && <div className="hint">{hint}</div>}
    </div>
  );
}

export function Badge({ tone = "", children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="loading" role="status">
      <span className="loading-dot" aria-hidden="true" />
      {label}…
    </div>
  );
}

/** Nothing to show yet. Say why, and offer the next step through `action` when there is one. */
export function Empty({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <div>{children}</div>
      {action && <div className="row">{action}</div>}
    </div>
  );
}

/** What to do next for a failed call, in one line, or null when the message says enough. */
export function nextStep(error: ApiError): string | null {
  if (error.code === "offline") return "Nothing was sent. Reconnect, then try again.";
  if (error.status === 0) return "Check your connection and that the console's server is running, then try again.";
  if (error.status === 502 || error.status === 503 || error.status === 504) return "The admin API may be restarting. Wait a moment and try again.";
  if (error.status >= 500) return "Try again in a moment. If it keeps happening, look up the request id below in the server logs.";
  if (error.status === 429 && error.retryAfter === null) return "Wait a minute, then try again.";
  return null;
}

/** Shows an API failure: what went wrong, what to do, per-field errors and the request id for log lookups. */
export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  if (error instanceof ApiError) {
    const step = nextStep(error);
    return (
      <div className="banner bad" role="alert">
        <strong>{error.message}</strong>
        {step && <div>{step}</div>}
        {error.retryAfter !== null && <div>Try again in {error.retryAfter} seconds.</div>}
        {error.fields.length > 0 && (
          <ul className="field-errors">
            {error.fields.map((f, i) => (
              <li key={i}>
                <code>{f.path}</code>: {f.message}
              </li>
            ))}
          </ul>
        )}
        {error.requestId && <div className="hint">Request id: <span className="mono">{error.requestId}</span></div>}
      </div>
    );
  }
  return (
    <div className="banner bad" role="alert">
      {error instanceof Error ? error.message : "Something went wrong."}
    </div>
  );
}

export function Banner({ tone, children }: { tone: "warn" | "bad" | "info" | "ok"; children: ReactNode }) {
  return (
    <div className={`banner ${tone}`} role={tone === "bad" ? "alert" : "status"}>
      {children}
    </div>
  );
}

interface FieldShell {
  label: string;
  error?: string;
  hint?: string;
}
export interface FieldIds {
  id: string;
  labelId: string;
  describedBy?: string;
}

/** Label, control and one line of help or error, wired together for screen readers. */
export function Field({ label, error, hint, children }: FieldShell & { children: (ids: FieldIds) => ReactNode }) {
  const id = useId();
  const labelId = `${id}-l`;
  const describedBy = error ? `${id}-e` : hint ? `${id}-h` : undefined;
  return (
    <div className="field">
      <label className="lbl" id={labelId} htmlFor={id}>
        {label}
      </label>
      {children({ id, labelId, describedBy })}
      {error ? (
        <span className="err" id={`${id}-e`}>
          {error}
        </span>
      ) : (
        hint && (
          <span className="hint" id={`${id}-h`}>
            {hint}
          </span>
        )
      )}
    </div>
  );
}

type InputExtras = Omit<React.InputHTMLAttributes<HTMLInputElement>, "onChange" | "value" | "id"> & {
  value: string;
  onChange: (value: string) => void;
};
export function TextField({ label, error, hint, onChange, ...rest }: FieldShell & InputExtras) {
  return (
    <Field label={label} error={error} hint={hint}>
      {({ id, describedBy }) => <input id={id} aria-invalid={!!error} aria-describedby={describedBy} onChange={(e) => onChange(e.target.value)} {...rest} />}
    </Field>
  );
}

export function AreaField({ label, error, hint, value, onChange, rows = 4, maxLength }: FieldShell & { value: string; onChange: (v: string) => void; rows?: number; maxLength?: number }) {
  return (
    <Field label={label} error={error} hint={hint}>
      {({ id, describedBy }) => (
        <textarea id={id} rows={rows} value={value} maxLength={maxLength} aria-invalid={!!error} aria-describedby={describedBy} onChange={(e) => onChange(e.target.value)} />
      )}
    </Field>
  );
}

export function SelectField({
  label, error, hint, value, onChange, options, placeholder,
}: FieldShell & { value: string; onChange: (v: string) => void; options: { value: string; label: string }[]; placeholder?: string }) {
  return (
    <Field label={label} error={error} hint={hint}>
      {({ id, describedBy }) => (
        <select id={id} value={value} aria-invalid={!!error} aria-describedby={describedBy} onChange={(e) => onChange(e.target.value)}>
          {placeholder !== undefined && <option value="">{placeholder}</option>}
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      )}
    </Field>
  );
}

interface CheckProps {
  label: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  hint?: string;
  disabled?: boolean;
  /** "switch" draws an on/off switch and tells assistive tech it is one. */
  variant?: "check" | "switch";
}
export function CheckField({ label, checked, onChange, hint, disabled, variant = "check" }: CheckProps) {
  const id = useId();
  const isSwitch = variant === "switch";
  return (
    <div className="check-field">
      <label className="check">
        <input
          type="checkbox"
          role={isSwitch ? "switch" : undefined}
          className={isSwitch ? "switch" : undefined}
          checked={checked}
          disabled={disabled}
          aria-describedby={hint ? `${id}-h` : undefined}
          onChange={(e) => onChange(e.target.checked)}
        />
        <span>{label}</span>
      </label>
      {hint && (
        <span className="hint" id={`${id}-h`}>
          {hint}
        </span>
      )}
    </div>
  );
}

/** On/off switch. Space toggles it, like any checkbox. */
export const Toggle = (p: Omit<CheckProps, "variant">) => <CheckField {...p} variant="switch" />;

/**
 * Arrow-key movement shared by tabs, segmented controls and the stepper.
 * Left/Up go back, Right/Down go forward (wrapping), Home/End jump to the ends; disabled items are skipped.
 */
function useRovingKeys(count: number, onMove: (index: number) => void, isDisabled: (index: number) => boolean = () => false) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const keyDown = (index: number) => (e: ReactKeyboardEvent) => {
    const enabled = Array.from({ length: count }, (_, i) => i).filter((i) => !isDisabled(i));
    if (enabled.length === 0) return;
    const step = ({ ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 } as Record<string, number>)[e.key];
    let next: number | undefined;
    if (e.key === "Home") next = enabled[0];
    else if (e.key === "End") next = enabled[enabled.length - 1];
    else if (step) {
      const at = enabled.indexOf(index);
      const from = at === -1 ? (step > 0 ? -1 : 0) : at;
      next = enabled[(from + step + enabled.length) % enabled.length];
    }
    if (next === undefined) return;
    e.preventDefault();
    refs.current[next]?.focus();
    onMove(next);
  };
  return { refs, keyDown };
}

export function Tabs<K extends string>({ tabs, active, onChange }: { tabs: { key: K; label: string }[]; active: K; onChange: (k: K) => void }) {
  const { refs, keyDown } = useRovingKeys(tabs.length, (i) => onChange(tabs[i]!.key));
  const activeIndex = Math.max(0, tabs.findIndex((t) => t.key === active));
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t, i) => (
        <button
          key={t.key}
          ref={(el) => { refs.current[i] = el; }}
          role="tab"
          type="button"
          aria-selected={t.key === active}
          tabIndex={i === activeIndex ? 0 : -1}
          onKeyDown={keyDown(i)}
          onClick={() => onChange(t.key)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

export interface SegmentOption<V extends string> {
  value: V;
  label: string;
  disabled?: boolean;
}

/** A small single-choice control. Behaves as a radio group: arrows move the choice, Tab leaves it. */
export function Segmented<V extends string>({
  options, value, onChange, label, labelledBy,
}: {
  options: SegmentOption<V>[];
  value: V;
  onChange: (v: V) => void;
  /** Accessible name; use labelledBy instead when a visible label exists (e.g. from Field). */
  label?: string;
  labelledBy?: string;
}) {
  const disabled = (i: number) => !!options[i]?.disabled;
  const { refs, keyDown } = useRovingKeys(options.length, (i) => options[i]!.value !== value && onChange(options[i]!.value), disabled);
  if (options.length === 0) return null;
  const selected = options.findIndex((o) => o.value === value && !o.disabled);
  const focusable = selected !== -1 ? selected : options.findIndex((o) => !o.disabled);
  return (
    <div className="segmented" role="radiogroup" aria-label={labelledBy ? undefined : label} aria-labelledby={labelledBy}>
      {options.map((o, i) => (
        <button
          key={o.value}
          ref={(el) => { refs.current[i] = el; }}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          disabled={o.disabled}
          tabIndex={i === focusable ? 0 : -1}
          onKeyDown={keyDown(i)}
          onClick={() => o.value !== value && onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** A form block with a heading and an optional description, separated from its neighbours by a hairline. */
export function FormSection({ title, description, actions, children, id }: { title: string; description?: ReactNode; actions?: ReactNode; children: ReactNode; id?: string }) {
  const headingId = useId();
  return (
    <section className="form-section" aria-labelledby={headingId} id={id}>
      <div className="form-section-grid">
        <div className="form-section-head">
          <h2 id={headingId}>{title}</h2>
          {description && <div className="hint">{description}</div>}
          {actions && <div className="row form-section-actions">{actions}</div>}
        </div>
        <div className="form-section-body stack">{children}</div>
      </div>
    </section>
  );
}

export interface Step {
  title: string;
  description?: string;
  /** "complete" shows a tick, "error" flags the step so people can find what to fix. */
  state?: "complete" | "error";
}

/**
 * Step navigation for multi-step forms. `current` is clamped into range.
 * Without onSelect the steps are shown but not clickable.
 */
export function Stepper({
  steps, current, onSelect, label = "Steps", orientation = "vertical",
}: {
  steps: Step[];
  current: number;
  onSelect?: (index: number) => void;
  label?: string;
  orientation?: "vertical" | "horizontal";
}) {
  const { refs, keyDown } = useRovingKeys(steps.length, () => undefined);
  if (steps.length === 0) return null;
  const at = Number.isFinite(current) ? Math.min(Math.max(Math.trunc(current), 0), steps.length - 1) : 0;
  return (
    <nav className={`stepper ${orientation}`} aria-label={label}>
      <ol>
        {steps.map((s, i) => {
          const isCurrent = i === at;
          const classes = ["step", isCurrent && "is-current", s.state === "complete" && "is-complete", s.state === "error" && "is-error"].filter(Boolean).join(" ");
          const body = (
            <>
              <span className="step-marker" aria-hidden="true">
                {s.state === "error" ? "!" : s.state === "complete" ? "✓" : i + 1}
              </span>
              <span className="step-text">
                <span className="step-title">{s.title}</span>
                {s.description && <span className="step-desc">{s.description}</span>}
                {s.state && <span className="sr-only">{s.state === "error" ? " (needs attention)" : " (complete)"}</span>}
              </span>
            </>
          );
          return (
            <li key={i} className={classes}>
              {onSelect ? (
                <button
                  type="button"
                  className="step-btn"
                  ref={(el) => { refs.current[i] = el; }}
                  aria-current={isCurrent ? "step" : undefined}
                  tabIndex={isCurrent ? 0 : -1}
                  onKeyDown={keyDown(i)}
                  onClick={() => onSelect(i)}
                >
                  {body}
                </button>
              ) : (
                <div className="step-btn" aria-current={isCurrent ? "step" : undefined}>
                  {body}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

/** Main content with a sticky side panel (a live preview, a summary). The panel drops below the content when narrow. */
export function SidePanelLayout({ children, aside, asideLabel }: { children: ReactNode; aside: ReactNode; asideLabel: string }) {
  return (
    <div className="split">
      <div className="split-grid">
        <div className="split-main">{children}</div>
        <aside className="split-aside" aria-label={asideLabel}>
          {aside}
        </aside>
      </div>
    </div>
  );
}

const FOCUSABLE = 'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])';

interface OverlayProps {
  title: string;
  onClose: () => void;
  children: ReactNode;
  /** Pinned action bar (Cancel / Save) that stays visible while the body scrolls. */
  footer?: ReactNode;
}

/** Dialog shell used for drawers and modals: closes on Escape and on backdrop click, keeps focus inside. */
function Overlay({ title, onClose, center, children, footer }: OverlayProps & { center: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const headingId = useId();
  // Parents often pass a fresh arrow each render; keep the latest without re-running the focus effect.
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  });
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    ref.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeRef.current();
      if (e.key !== "Tab" || !ref.current) return;
      const items = Array.from(ref.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      const first = items[0];
      const last = items[items.length - 1];
      if (!first || !last) return e.preventDefault();
      const active = document.activeElement;
      if (e.shiftKey && (active === first || active === ref.current)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && active === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      previous?.focus?.();
    };
  }, []);
  return createPortal(
    <div className={`overlay ${center ? "center" : ""}`} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby={headingId} className={center ? "modal" : "drawer"}>
        <div className="dialog-head">
          <h2 id={headingId}>{title}</h2>
          <button type="button" className="ghost small" onClick={onClose} aria-label="Close">
            Close
          </button>
        </div>
        <div className="dialog-body">{children}</div>
        {footer && <div className="dialog-foot">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}
export const Drawer = (p: OverlayProps) => <Overlay {...p} center={false} />;
export const Modal = (p: OverlayProps) => <Overlay {...p} center />;

/** Two-click delete: first click arms it, second click confirms. */
export function ConfirmButton({ label, confirmLabel = "Confirm", onConfirm, disabled, className = "danger small" }: { label: string; confirmLabel?: string; onConfirm: () => void; disabled?: boolean; className?: string }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(t);
  }, [armed]);
  return (
    <button
      type="button"
      className={`${className}${armed ? " armed" : ""}`}
      disabled={disabled}
      onClick={() => {
        if (armed) {
          setArmed(false);
          onConfirm();
        } else setArmed(true);
      }}
    >
      {armed ? confirmLabel : label}
    </button>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className="small"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setDone(true);
          setTimeout(() => setDone(false), 1500);
        } catch {
          setDone(false);
        }
      }}
    >
      {done ? "Copied" : label}
    </button>
  );
}

export function LoadMore({ hasMore, loading, onClick }: { hasMore: boolean; loading: boolean; onClick: () => void }) {
  if (!hasMore) return null;
  return (
    <div className="row end load-more">
      <button type="button" onClick={onClick} disabled={loading}>
        {loading ? "Loading…" : "Load more"}
      </button>
    </div>
  );
}

export function Json({ value }: { value: unknown }) {
  return <pre>{JSON.stringify(value, null, 2)}</pre>;
}

/** Follows the browser's idea of being online; true where the browser cannot tell. */
export function useOnline(): boolean {
  const [online, setOnline] = useState(() => (typeof navigator === "undefined" ? true : navigator.onLine !== false));
  useEffect(() => {
    const up = () => setOnline(true);
    const down = () => setOnline(false);
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    return () => {
      window.removeEventListener("online", up);
      window.removeEventListener("offline", down);
    };
  }, []);
  return online;
}

export function OfflineBanner() {
  const online = useOnline();
  if (online) return null;
  return (
    <Banner tone="warn">
      <strong>You are offline.</strong> Nothing you change is saved until the connection is back. This page reconnects by itself.
    </Banner>
  );
}

export function InsecureBanner() {
  return (
    <div className="banner warn insecure" role="status">
      <strong>Not using HTTPS.</strong> Passwords and session cookies travel unencrypted. Use this only on a trusted home network, or put the dashboard
      behind HTTPS.
    </div>
  );
}
