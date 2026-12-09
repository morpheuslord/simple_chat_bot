import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

// Mid-tone colours that stay readable on both the light and dark surface.
export const PALETTE = ["#3b73e6", "#2fa66a", "#e0a030", "#d9534f", "#8a63d2", "#2bb3c0", "#d97fb5", "#7d8794"];

export interface ChartSeries {
  key: string;
  label: string;
}

interface Props {
  data: Record<string, string | number>[];
  xKey: string;
  series: ChartSeries[];
  kind?: "bar" | "line";
  stacked?: boolean;
  height?: number;
  format?: (value: number) => string;
  /** Text summary for screen readers. */
  summary: string;
}

/** One small wrapper so every chart in the app looks and behaves the same. */
export function SeriesChart({ data, xKey, series, kind = "bar", stacked = true, height = 240, format, summary }: Props) {
  if (data.length === 0) return <div className="muted">No data in this range.</div>;
  const tooltipFormat = (v: unknown) => (typeof v === "number" && format ? format(v) : String(v));
  const axes = (
    <>
      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
      <XAxis dataKey={xKey} tick={{ fontSize: 11, fill: "var(--muted)" }} />
      <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} tickFormatter={(v: number) => (format ? format(v) : String(v))} width={60} />
      <Tooltip formatter={tooltipFormat} contentStyle={{ background: "var(--surface)", border: "1px solid var(--border)", color: "var(--text)" }} />
      <Legend wrapperStyle={{ fontSize: 12 }} />
    </>
  );
  return (
    <div role="img" aria-label={summary} style={{ width: "100%", height }}>
      <ResponsiveContainer>
        {kind === "line" ? (
          <LineChart data={data}>
            {axes}
            {series.map((s, i) => (
              <Line key={s.key} dataKey={s.key} name={s.label} stroke={PALETTE[i % PALETTE.length]} dot={false} strokeWidth={2} />
            ))}
          </LineChart>
        ) : (
          <BarChart data={data}>
            {axes}
            {series.map((s, i) => (
              <Bar key={s.key} dataKey={s.key} name={s.label} fill={PALETTE[i % PALETTE.length]} stackId={stacked ? "a" : undefined} />
            ))}
          </BarChart>
        )}
      </ResponsiveContainer>
    </div>
  );
}
