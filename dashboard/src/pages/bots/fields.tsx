import type { ReactNode } from "react";
import { Field, Segmented, TextField, type SegmentOption } from "../../components/ui";
import { BotForm, type Range } from "../../lib/botForm";

/*
 * Controls the bot editor needs beyond the shared ones in components/ui.
 * They are thin wrappers over Field, so labels, hints and errors read the same everywhere.
 */

/**
 * Wraps editable controls. When read-only, the browser disables every control inside it
 * (inputs, add/remove buttons, uploads), so a view-only account cannot change anything.
 */
export function Editable({ readOnly, children }: { readOnly: boolean; children: ReactNode }) {
  return (
    <fieldset className="editable" disabled={readOnly}>
      {children}
    </fieldset>
  );
}

/** Edits a list of rows (links, pleasantries, weights, starter questions). `max` stops the add button. */
export function RowList<T>({
  rows, onChange, blank, render, addLabel, max, itemName = "row",
}: {
  rows: T[];
  onChange: (rows: T[]) => void;
  blank: T;
  render: (row: T, set: (r: T) => void, index: number) => ReactNode;
  addLabel: string;
  max?: number;
  itemName?: string;
}) {
  const full = max !== undefined && rows.length >= max;
  return (
    <div className="stack row-list">
      {rows.map((row, i) => (
        <div key={i} className="row form-row top">
          {render(row, (r) => onChange(rows.map((x, j) => (j === i ? r : x))), i)}
          <button type="button" className="small" onClick={() => onChange(rows.filter((_, j) => j !== i))} aria-label={`Remove ${itemName} ${i + 1}`}>
            Remove
          </button>
        </div>
      ))}
      <div className="row">
        <button type="button" className="small" disabled={full} onClick={() => onChange([...rows, blank])}>
          {addLabel}
        </button>
        {max !== undefined && (
          <span className="hint">
            {rows.length} of {max}
          </span>
        )}
      </div>
    </div>
  );
}

/** A labelled Segmented control for a short list of choices. */
export function ChoiceField<V extends string>({
  label, hint, error, value, options, onChange,
}: {
  label: string;
  hint?: string;
  error?: string;
  value: V;
  options: SegmentOption<V>[];
  onChange: (v: V) => void;
}) {
  return (
    <Field label={label} hint={hint} error={error}>
      {({ labelId }) => <Segmented labelledBy={labelId} options={options} value={value} onChange={onChange} />}
    </Field>
  );
}

/**
 * A whole number with known bounds: a slider for quick changes and a box for exact values.
 * The box accepts anything so the bounds check can say what is wrong; an empty box is NaN.
 */
export function RangeField({
  label, hint, error, value, range, unit = "px", onChange,
}: {
  label: string;
  hint?: string;
  error?: string;
  value: number;
  range: Range;
  unit?: string;
  onChange: (v: number) => void;
}) {
  const shown = Number.isFinite(value) ? value : "";
  const slider = Number.isFinite(value) ? Math.min(range.max, Math.max(range.min, value)) : range.min;
  return (
    <Field label={label} error={error} hint={hint ?? `${range.min} to ${range.max} ${unit}`}>
      {({ id, describedBy }) => (
        <div className="range-row">
          <input
            type="range"
            min={range.min}
            max={range.max}
            step={1}
            value={slider}
            aria-label={`${label} slider`}
            onChange={(e) => onChange(Number(e.target.value))}
          />
          <input
            id={id}
            type="number"
            inputMode="numeric"
            min={range.min}
            max={range.max}
            step={1}
            value={shown}
            aria-invalid={!!error}
            aria-describedby={describedBy}
            onChange={(e) => onChange(e.target.value.trim() === "" ? Number.NaN : Number(e.target.value))}
          />
          <span className="range-unit">{unit}</span>
        </div>
      )}
    </Field>
  );
}

/**
 * A colour as #rrggbb with a picker beside the text box. With `derived` the colour is optional:
 * null means "let the widget derive it", shown as the derived value and offered as a reset.
 */
export function ColorField({
  label, hint, error, value, onChange, derived,
}: {
  label: string;
  hint?: string;
  error?: string;
  value: string | null;
  onChange: (v: string | null) => void;
  /** The widget's own colour for this slot while it is unset; makes the field optional. */
  derived?: string;
}) {
  const optional = derived !== undefined;
  const isDerived = optional && value === null;
  const swatch = BotForm.isColor(value) ? value : BotForm.isColor(derived) ? derived : "#000000";
  const help = hint ?? (isDerived ? `Derived from your colours (${derived}).` : optional ? "Set by you. Reset to let the widget work it out." : undefined);
  return (
    <Field label={label} hint={help} error={error}>
      {({ id, describedBy }) => (
        <div className="color-row" data-derived={isDerived || undefined}>
          <input type="color" aria-label={`${label} picker`} value={swatch.toLowerCase()} onChange={(e) => onChange(e.target.value.toUpperCase())} />
          <input
            id={id}
            className="mono color-hex"
            value={value ?? ""}
            placeholder={isDerived ? derived : "#RRGGBB"}
            spellCheck={false}
            autoComplete="off"
            aria-invalid={!!error}
            aria-describedby={describedBy}
            onChange={(e) => onChange(optional && e.target.value.trim() === "" ? null : e.target.value.trim())}
          />
          {optional &&
            (isDerived ? (
              <span className="badge">derived</span>
            ) : (
              <button type="button" className="small" onClick={() => onChange(null)} aria-label={`Reset ${label} to derived`}>
                Reset to derived
              </button>
            ))}
        </div>
      )}
    </Field>
  );
}

/** A single-line text with a live character count against its cap (no hard stop, the check explains). */
export function LineField({ label, hint, error, value, max, onChange, placeholder }: { label: string; hint?: string; error?: string; value: string; max: number; onChange: (v: string) => void; placeholder?: string }) {
  const count = `${BotForm.chars(value.trim())} / ${max}`;
  return <TextField label={label} hint={hint ? `${hint} ${count}` : count} error={error} value={value} placeholder={placeholder} onChange={onChange} />;
}
