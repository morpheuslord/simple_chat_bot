import { Component, useState, type ErrorInfo, type ReactNode } from "react";
import { BrandMark } from "./ui";

/*
 * Catches a crash while drawing the page, so one broken view never leaves a blank screen.
 * The fallback says what happened, offers Try again and Reload, and gives an error id that
 * matches the console log entry, so a report can point at the right stack trace.
 */

interface Props {
  children: ReactNode;
  /** When this value changes (for example the route), a crashed view gets another chance. */
  resetKey?: unknown;
  /** "page" fills the content area beside the navigation; "app" takes the whole window. */
  scope?: "app" | "page";
  /** What Reload does; a full page reload unless a test swaps it. */
  reload?: () => void;
}

interface State {
  error: Error | null;
  id: string | null;
  resetKey: unknown;
}

export function newErrorId(): string {
  const raw = typeof crypto !== "undefined" && typeof crypto.randomUUID === "function" ? crypto.randomUUID() : Math.random().toString(16).slice(2) + Date.now().toString(16);
  return raw.replace(/-/g, "").slice(0, 10);
}

/** A failed lazy chunk usually means a newer console was deployed while this tab stayed open. */
export function isStaleBundle(error: Error): boolean {
  return /dynamically imported module|Importing a module script failed|ChunkLoadError|Loading chunk/i.test(`${error.name} ${error.message}`);
}

export class ErrorBoundary extends Component<Props, State> {
  override state: State = { error: null, id: null, resetKey: undefined };

  static getDerivedStateFromError(error: unknown): Partial<State> {
    return { error: error instanceof Error ? error : new Error(String(error)), id: newErrorId() };
  }

  static getDerivedStateFromProps(props: Props, state: State): Partial<State> | null {
    if (props.resetKey === state.resetKey) return null;
    // A new route clears an earlier crash; the first render only records the key.
    return state.error ? { error: null, id: null, resetKey: props.resetKey } : { resetKey: props.resetKey };
  }

  override componentDidCatch(error: unknown, info: ErrorInfo): void {
    console.error(`[console] error id ${this.state.id ?? "unknown"}`, error, info.componentStack);
  }

  private readonly reset = () => this.setState({ error: null, id: null });

  override render() {
    const { error, id } = this.state;
    if (!error || !id) return this.props.children;
    return <CrashScreen error={error} id={id} scope={this.props.scope ?? "app"} onRetry={this.reset} onReload={this.props.reload ?? (() => location.reload())} />;
  }
}

function CrashScreen({ error, id, scope, onRetry, onReload }: { error: Error; id: string; scope: "app" | "page"; onRetry: () => void; onReload: () => void }) {
  const [copied, setCopied] = useState<"yes" | "no" | null>(null);
  const stale = isStaleBundle(error);
  const report = [`Error id: ${id}`, `Page: ${typeof location === "undefined" ? "" : location.pathname}`, `Message: ${error.message}`, `When: ${new Date().toISOString()}`].join("\n");
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(report);
      setCopied("yes");
    } catch {
      setCopied("no");
    }
  };
  return (
    <div className={`crash ${scope}`} role="alert" aria-labelledby={`crash-${id}`}>
      <div className="crash-panel">
        {scope === "app" && <BrandMark size={44} />}
        <h1 id={`crash-${id}`}>{stale ? "A newer version of the console is ready" : "This page stopped working"}</h1>
        <p className="sub">
          {stale
            ? "Part of the console could not load, usually because it was updated while this tab was open. Reload to get the new version."
            : "Something broke while drawing it. Nothing you saved is lost. Try again, or reload the console. If it keeps happening, send the error id to whoever runs this install."}
        </p>
        <dl className="kv compact crash-id">
          <dt>Error id</dt>
          <dd className="mono">{id}</dd>
        </dl>
        <div className="row">
          <button type="button" className="primary" onClick={onReload}>
            Reload
          </button>
          {!stale && (
            <button type="button" onClick={onRetry}>
              Try again
            </button>
          )}
          <button type="button" className="ghost" onClick={() => void copy()}>
            {copied === "yes" ? "Copied" : "Copy error id"}
          </button>
        </div>
        {copied === "no" && <p className="hint">Copying is blocked in this browser. Select the error id above and copy it by hand.</p>}
      </div>
    </div>
  );
}
