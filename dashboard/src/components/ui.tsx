import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ApiError } from "../api/client";

// All text below is rendered as React text nodes, so server strings are always escaped.

export function PageHead({ title, subtitle, children }: { title: string; subtitle?: string; children?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {subtitle && <div className="muted">{subtitle}</div>}
      </div>
      <div className="row">{children}</div>
    </div>
  );
}

export function Card({ title, children, actions }: { title?: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="card">
      {(title || actions) && (
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
          {title && <h2 style={{ margin: 0 }}>{title}</h2>}
          <div className="row">{actions}</div>
        </div>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="stat">
      <div className="v">{value}</div>
      <div className="l">{label}</div>
      {hint && <div className="hint">{hint}</div>}
    </div>
  );
}

export type Tone = "ok" | "warn" | "bad" | "info" | "";
export function Badge({ tone = "", children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="muted" role="status">
      {label}…
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="muted" style={{ padding: "12px 0" }}>{children}</div>;
}

/** Shows an API failure: safe message, per-field errors and the request id for log lookups. */
export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  if (error instanceof ApiError) {
    return (
      <div className="banner bad" role="alert">
        <strong>{error.message}</strong>
        {error.status === 0 && <div>Cannot reach the admin API.</div>}
        {error.retryAfter !== null && <div>Try again in {error.retryAfter} seconds.</div>}
        {error.fields.length > 0 && (
          <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
            {error.fields.map((f, i) => (
              <li key={i}>
                <code>{f.path}</code>: {f.message}
              </li>
            ))}
          </ul>
        )}
        {error.requestId && <div className="hint">Request id: {error.requestId}</div>}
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

function FieldFrame({ label, error, hint, children }: FieldShell & { children: (ids: { id: string; describedBy?: string }) => ReactNode }) {
  const id = useId();
  const describedBy = error ? `${id}-e` : hint ? `${id}-h` : undefined;
  return (
    <label className="field" htmlFor={id}>
      <span className="lbl">{label}</span>
      {children({ id, describedBy })}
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
    </label>
  );
}

type InputExtras = Omit<React.InputHTMLAttributes<HTMLInputElement>, "onChange" | "value" | "id"> & {
  value: string;
  onChange: (value: string) => void;
};
export function TextField({ label, error, hint, onChange, ...rest }: FieldShell & InputExtras) {
  return (
    <FieldFrame label={label} error={error} hint={hint}>
      {({ id, describedBy }) => <input id={id} aria-invalid={!!error} aria-describedby={describedBy} onChange={(e) => onChange(e.target.value)} {...rest} />}
    </FieldFrame>
  );
}

export function AreaField({ label, error, hint, value, onChange, rows = 4, maxLength }: FieldShell & { value: string; onChange: (v: string) => void; rows?: number; maxLength?: number }) {
  return (
    <FieldFrame label={label} error={error} hint={hint}>
      {({ id, describedBy }) => (
        <textarea id={id} rows={rows} value={value} maxLength={maxLength} aria-invalid={!!error} aria-describedby={describedBy} onChange={(e) => onChange(e.target.value)} />
      )}
    </FieldFrame>
  );
}

export function SelectField({
  label, error, hint, value, onChange, options, placeholder,
}: FieldShell & { value: string; onChange: (v: string) => void; options: { value: string; label: string }[]; placeholder?: string }) {
  return (
    <FieldFrame label={label} error={error} hint={hint}>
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
    </FieldFrame>
  );
}

export function CheckField({ label, checked, onChange, hint }: { label: string; checked: boolean; onChange: (v: boolean) => void; hint?: string }) {
  return (
    <label className="check">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}</span>
      {hint && <span className="hint">{hint}</span>}
    </label>
  );
}

export function Tabs<K extends string>({ tabs, active, onChange }: { tabs: { key: K; label: string }[]; active: K; onChange: (k: K) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button key={t.key} role="tab" aria-selected={t.key === active} onClick={() => onChange(t.key)}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

/** Dialog shell used for drawers and modals: closes on Escape and on backdrop click, focuses itself. */
function Overlay({ title, onClose, center, children }: { title: string; onClose: () => void; center: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      previous?.focus?.();
    };
  }, [onClose]);
  return (
    <div className={`overlay ${center ? "center" : ""}`} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-label={title} className={center ? "modal" : "drawer"}>
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
          <h2 style={{ margin: 0 }}>{title}</h2>
          <button onClick={onClose} aria-label="Close">
            Close
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
export const Drawer = (p: { title: string; onClose: () => void; children: ReactNode }) => <Overlay {...p} center={false} />;
export const Modal = (p: { title: string; onClose: () => void; children: ReactNode }) => <Overlay {...p} center />;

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
      className={className}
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
    <div className="row end" style={{ marginTop: 8 }}>
      <button onClick={onClick} disabled={loading}>
        {loading ? "Loading…" : "Load more"}
      </button>
    </div>
  );
}

export function Json({ value }: { value: unknown }) {
  return <pre>{JSON.stringify(value, null, 2)}</pre>;
}

export function InsecureBanner() {
  return (
    <Banner tone="warn">
      <strong>Not using HTTPS.</strong> This connection is unencrypted, so passwords and session cookies can be read on the network. Use it only on a trusted
      home network, or put the dashboard behind HTTPS.
    </Banner>
  );
}

