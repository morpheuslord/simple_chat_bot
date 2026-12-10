import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { ReplyLabel } from "../api/types";
import { Empty } from "./ui";

// Mid-tone colours that stay readable on both the light and dark surface. The first is the console's signal colour.
export const PALETTE = ["#2aa3ad", "#d29a3a", "#6aa874", "#d0503f", "#9a82c9", "#8a949c", "#b8577e", "#a7a04a"];

// Reply labels keep the same colour on every chart: the signal colour for answers, warm for deflections, red for abuse.
export const LABEL_COLORS: Record<ReplyLabel, string> = {
  answered: "#2aa3ad",
  pleasantry: "#86c3c8",
  not_in_knowledge: "#d29a3a",
  unavailable: "#8a949c",
  off_topic: "#d9774a",
  sensitive: "#9a82c9",
  injection: "#d0503f",
  abusive: "#b8577e",
};

export interface ChartSeries {
  key: string;
  label: string;
  /** Fixed colour for this series; otherwise taken from PALETTE by position. */
  color?: string;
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
  if (data.length === 0) return <Empty>No data in this range.</Empty>;
  const tooltipFormat = (v: unknown) => (typeof v === "number" && format ? format(v) : String(v));
  const axes = (
    <>
      <CartesianGrid vertical={false} stroke="var(--line)" />
      <XAxis dataKey={xKey} tick={{ fontSize: 11, fill: "var(--muted)" }} tickLine={false} axisLine={{ stroke: "var(--line-strong)" }} />
      <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} tickFormatter={(v: number) => (format ? format(v) : String(v))} width={60} tickLine={false} axisLine={false} />
      <Tooltip
        formatter={tooltipFormat}
        cursor={{ fill: "var(--accent-soft)", stroke: "var(--line-strong)" }}
        contentStyle={{ background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 6, color: "var(--text)", fontSize: 12.5, boxShadow: "var(--shadow-pop)" }}
        labelStyle={{ color: "var(--muted)", marginBottom: 4 }}
      />
      <Legend wrapperStyle={{ fontSize: 12, paddingTop: 6 }} iconType="square" iconSize={9} />
    </>
  );
  return (
    <div role="img" aria-label={summary} style={{ width: "100%", height }}>
      <ResponsiveContainer>
        {kind === "line" ? (
          <LineChart data={data}>
            {axes}
            {series.map((s, i) => (
              <Line key={s.key} dataKey={s.key} name={s.label} stroke={s.color ?? PALETTE[i % PALETTE.length]} dot={false} strokeWidth={1.75} />
            ))}
          </LineChart>
        ) : (
          <BarChart data={data}>
            {axes}
            {series.map((s, i) => (
              <Bar key={s.key} dataKey={s.key} name={s.label} fill={s.color ?? PALETTE[i % PALETTE.length]} stackId={stacked ? "a" : undefined} maxBarSize={36} />
            ))}
          </BarChart>
        )}
      </ResponsiveContainer>
    </div>
  );
}
