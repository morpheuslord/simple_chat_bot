import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { REPLY_LABELS } from "../api/types";
import { useApi } from "../app/context";
import { SeriesChart } from "../components/Chart";
import { BotSelect } from "../components/pickers";
import { Card, ErrorNote, Loading, PageHead, SelectField, Stat } from "../components/ui";
import { Format } from "../lib/format";

export function OverviewPage() {
  const api = useApi();
  const [range, setRange] = useState("24h");
  const [botId, setBotId] = useState("");
  const q = useQuery({ queryKey: ["overview", range, botId], queryFn: () => api.overview(range, botId || undefined), refetchInterval: 60_000 });
  const o = q.data;

  const rows = (o?.series ?? []).map((s) => ({
    bucket: range === "24h" ? new Date(s.bucket).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : s.bucket.slice(0, 10),
    ...Object.fromEntries(REPLY_LABELS.map((l) => [l, s.by_label[l] ?? 0])),
    verifications: s.verifications,
    blocks: s.blocks,
  }));

  return (
    <>
      <PageHead title="Overview" subtitle="Traffic, spend and what needs attention.">
        <SelectField label="Range" value={range} onChange={setRange} options={[{ value: "24h", label: "Last 24 hours" }, { value: "7d", label: "Last 7 days" }, { value: "30d", label: "Last 30 days" }]} />
        <BotSelect value={botId} onChange={setBotId} allowAll />
      </PageHead>
      <ErrorNote error={q.error} />
      {q.isPending && <Loading />}
      {o && (
        <>
          <div className="grid cols-4" style={{ marginBottom: 14 }}>
            <Stat label="Messages" value={Format.int(o.totals.messages)} />
            <Stat label="Answered" value={Format.int(o.totals.answered)} />
            <Stat label="Deflected" value={Format.int(o.totals.deflected)} />
            <Stat label="Blocked" value={Format.int(o.totals.blocked)} />
            <Stat label="Verifications" value={Format.int(o.totals.verifications)} />
            <Stat label="Spend today" value={Format.usd(o.spend.today_usd)} />
          </div>
          {(o.pending.held_items > 0 || o.pending.permanent_review > 0 || o.pending.failed_sources > 0) && (
            <Card title="Needs attention">
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                {o.pending.held_items > 0 && (
                  <li>
                    <Link to="/knowledge">{o.pending.held_items} held knowledge items</Link> waiting for review
                  </li>
                )}
                {o.pending.permanent_review > 0 && (
                  <li>
                    <Link to="/bans">{o.pending.permanent_review} bans</Link> flagged for a permanent decision
                  </li>
                )}
                {o.pending.failed_sources > 0 && (
                  <li>
                    <Link to="/knowledge">{o.pending.failed_sources} sources</Link> failed to ingest
                  </li>
                )}
              </ul>
            </Card>
          )}
          <Card title="Requests over time, by label">
            <SeriesChart
              data={rows}
              xKey="bucket"
              series={REPLY_LABELS.map((l) => ({ key: l, label: l }))}
              summary={`Stacked bars of requests per ${range === "24h" ? "hour" : "day"} by reply label`}
            />
          </Card>
          <Card title="Verifications and blocks">
            <SeriesChart data={rows} xKey="bucket" kind="line" series={[{ key: "verifications", label: "Verifications" }, { key: "blocks", label: "Blocks" }]} summary="Lines of verifications and blocks over time" height={180} />
          </Card>
          <Card title="Spend today per bot">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Bot</th>
                    <th className="num">Spent</th>
                    <th className="num">Cap</th>
                    <th className="num">Used</th>
                  </tr>
                </thead>
                <tbody>
                  {o.spend.per_bot.map((b) => {
                    const used = Number(b.cap_usd) > 0 ? Number(b.today_usd) / Number(b.cap_usd) : null;
                    return (
                      <tr key={b.bot_id}>
                        <td>{b.name}</td>
                        <td className="num">{Format.usd(b.today_usd)}</td>
                        <td className="num">{Format.usd(b.cap_usd)}</td>
                        <td className="num">{used === null ? Format.dash : <progress value={Math.min(used, 1)} max={1} aria-label={`${Format.pct(used, 0)} of cap`} />} {used !== null && Format.pct(used, 0)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </>
  );
}
