import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { REPLY_LABELS } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { LABEL_COLORS, SeriesChart } from "../components/Chart";
import { BotSelect } from "../components/pickers";
import { Card, Empty, ErrorNote, Loading, PageHead, SelectField, Stat } from "../components/ui";
import { Format } from "../lib/format";
import { sentence } from "./copy";
import "../styles/pages.css";

export function OverviewPage() {
  const api = useApi();
  const [range, setRange] = useState("24h");
  const [botId, setBotId] = useState("");
  const q = useQuery({ queryKey: ["overview", range, botId], queryFn: () => api.overview(range, botId || undefined), refetchInterval: 60_000 });
  const o = q.data;
  const { can } = useAuth();
  const canEditBots = can("bots", "edit");
  const quiet = !!o && o.totals.messages === 0;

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
      {q.error && (
        <>
          <ErrorNote error={q.error} />
          <div className="row page-retry">
            <button type="button" className="small" disabled={q.isFetching} onClick={() => void q.refetch()}>
              {q.isFetching ? "Trying again…" : "Try again"}
            </button>
          </div>
        </>
      )}
      {q.isPending && <Loading label="Loading traffic and spend" />}
      {o && (
        <>
          <div className="readouts">
            <Stat label="Messages" value={Format.int(o.totals.messages)} />
            <Stat label="Answered" tone="ok" value={Format.int(o.totals.answered)} />
            <Stat label="Deflected" tone="warn" value={Format.int(o.totals.deflected)} />
            <Stat label="Blocked" tone="bad" value={Format.int(o.totals.blocked)} />
            <Stat label="Verifications" value={Format.int(o.totals.verifications)} />
            <Stat label="Spend today" tone="info" value={Format.usd(o.spend.today_usd)} />
          </div>
          {(o.pending.held_items > 0 || o.pending.permanent_review > 0 || o.pending.failed_sources > 0) && (
            <Card title="Needs attention">
              <ul className="attention">
                {o.pending.held_items > 0 && (
                  <li>
                    <span className="count">{Format.int(o.pending.held_items)}</span>
                    <span>
                      <Link to="/knowledge">held knowledge items</Link> waiting for review
                    </span>
                  </li>
                )}
                {o.pending.permanent_review > 0 && (
                  <li>
                    <span className="count">{Format.int(o.pending.permanent_review)}</span>
                    <span>
                      <Link to="/bans">bans</Link> flagged for a permanent decision
                    </span>
                  </li>
                )}
                {o.pending.failed_sources > 0 && (
                  <li>
                    <span className="count">{Format.int(o.pending.failed_sources)}</span>
                    <span>
                      <Link to="/knowledge">sources</Link> failed to ingest
                    </span>
                  </li>
                )}
              </ul>
            </Card>
          )}
          {quiet ? (
            <Empty action={can("playground", "edit") ? <Link className="btn small" to="/playground">Try a bot in the playground</Link> : undefined}>
              No visitor messages in this range yet. Traffic, verifications and blocks show up here as soon as someone chats with one of your bots.
            </Empty>
          ) : (
            <Card title="Requests over time, by reply type">
              <SeriesChart
                data={rows}
                xKey="bucket"
                series={REPLY_LABELS.map((l) => ({ key: l, label: sentence(l), color: LABEL_COLORS[l] }))}
                summary={`Stacked bars of requests per ${range === "24h" ? "hour" : "day"} by reply type`}
              />
            </Card>
          )}
          <div className="grid cols-2 top">
            {!quiet && (
              <Card title="Verifications and blocks">
                <SeriesChart data={rows} xKey="bucket" kind="line" series={[{ key: "verifications", label: "Verifications" }, { key: "blocks", label: "Blocks" }]} summary="Lines of verifications and blocks over time" height={180} />
              </Card>
            )}
            <Card title="Spend today per bot">
              {o.spend.per_bot.length === 0 && (
                <Empty action={canEditBots ? <Link className="btn small primary" to="/bots/new">Create a bot</Link> : undefined}>
                  You have no bots yet, so nothing has been spent.
                </Empty>
              )}
              {o.spend.per_bot.length > 0 && (
                <div className="table-wrap">
                  <table className="stack-table">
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
                            <td data-label="Bot">{b.name}</td>
                            <td className="num" data-label="Spent">{Format.usd(b.today_usd)}</td>
                            <td className="num" data-label="Cap">{Format.usd(b.cap_usd)}</td>
                            <td className="num" data-label="Used">
                              {used === null ? (
                                Format.dash
                              ) : (
                                <span className="row end">
                                  <progress value={Math.min(used, 1)} max={1} aria-label={`${Format.pct(used, 0)} of cap`} />
                                  {Format.pct(used, 0)}
                                </span>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          </div>
        </>
      )}
    </>
  );
}
