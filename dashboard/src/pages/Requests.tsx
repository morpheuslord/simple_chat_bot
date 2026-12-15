import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { REPLY_LABELS, type RequestRow } from "../api/types";
import { useApi, usePagedList } from "../app/context";
import { IpReputation } from "../components/IpReputation";
import { BotSelect } from "../components/pickers";
import { LabelBadge, UsageTable } from "../components/Trace";
import { Badge, Card, Drawer, Empty, ErrorNote, Json, LoadMore, Loading, PageHead, SelectField, TextField } from "../components/ui";
import { Format } from "../lib/format";
import { sentence } from "./copy";
import "../styles/pages.css";

interface Filters {
  bot_id: string;
  kind: string;
  label: string;
  q: string;
  ip: string;
  session_id: string;
  country: string;
  from: string;
  to: string;
  min_score_delta: string;
}
const EMPTY: Filters = { bot_id: "", kind: "", label: "", q: "", ip: "", session_id: "", country: "", from: "", to: "", min_score_delta: "" };

/** Date input value (yyyy-mm-dd) to an ISO instant; bad input is dropped. */
function toIso(day: string, endOfDay: boolean): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return "";
  const d = new Date(`${day}T${endOfDay ? "23:59:59" : "00:00:00"}Z`);
  return Number.isNaN(d.getTime()) ? "" : d.toISOString();
}

export function RequestsPage() {
  const api = useApi();
  const [draft, setDraft] = useState<Filters>(EMPTY);
  const [applied, setApplied] = useState<Filters>(EMPTY);
  const [openId, setOpenId] = useState<number | null>(null);
  const set = (k: keyof Filters) => (v: string) => setDraft((d) => ({ ...d, [k]: v }));
  const reset = () => {
    setDraft(EMPTY);
    setApplied(EMPTY);
  };
  const filtered = Object.values(applied).some((v) => v !== "");
  const list = usePagedList<RequestRow>(["requests", applied], (cursor) =>
    api.requests({ ...applied, from: toIso(applied.from, false), to: toIso(applied.to, true), limit: 50, cursor }),
  );

  return (
    <>
      <PageHead title="Requests" subtitle="Every message visitors sent, what the bot did with it, and each security event." />
      <Card title="Filters">
        <form
          className="grid cols-4"
          onSubmit={(e) => {
            e.preventDefault();
            setApplied(draft);
          }}
        >
          <BotSelect value={draft.bot_id} onChange={set("bot_id")} allowAll />
          <SelectField label="Type" value={draft.kind} onChange={set("kind")} placeholder="Chat and security" options={[{ value: "chat", label: "Chat messages" }, { value: "security", label: "Security events" }]} />
          <SelectField label="Reply type" value={draft.label} onChange={set("label")} placeholder="Any reply type" options={REPLY_LABELS.map((l) => ({ value: l, label: sentence(l) }))} />
          <TextField label="Text contains" value={draft.q} onChange={set("q")} maxLength={200} />
          <TextField label="IP address (exact)" value={draft.ip} onChange={set("ip")} maxLength={45} />
          <TextField label="Session id" value={draft.session_id} onChange={set("session_id")} maxLength={100} />
          <TextField label="Country code" value={draft.country} onChange={(v) => set("country")(v.toUpperCase())} maxLength={2} placeholder="DE" />
          <TextField label="Min score change" value={draft.min_score_delta} onChange={set("min_score_delta")} inputMode="numeric" />
          <TextField label="From" type="date" value={draft.from} onChange={set("from")} />
          <TextField label="To" type="date" value={draft.to} onChange={set("to")} />
          <div className="row filter-actions">
            <button className="primary" type="submit">Apply filters</button>
            <button type="button" onClick={reset}>Clear filters</button>
          </div>
        </form>
      </Card>
      <ErrorNote error={list.error} />
      {list.isPending && <Loading label="Loading requests" />}
      {!list.isPending && !list.error && list.items.length === 0 && (
        <Empty action={filtered && <button type="button" className="small" onClick={reset}>Clear filters</button>}>
          {filtered
            ? "No requests match these filters. Widen the dates or clear a filter to see more."
            : "No requests yet. They appear here as soon as a visitor sends a message to one of your bots."}
        </Empty>
      )}
      {list.items.length > 0 && (
        <Card title={`${list.items.length}${list.hasMore ? "+" : ""} ${list.items.length === 1 && !list.hasMore ? "request" : "requests"}`}>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Bot</th>
                  <th>Reply type</th>
                  <th>Message</th>
                  <th>IP</th>
                  <th>Country</th>
                  <th className="num">Score</th>
                  <th>Outcome</th>
                </tr>
              </thead>
              <tbody>
                {list.items.map((r) => (
                  <tr key={r.id} className="clickable" tabIndex={0} aria-label={`Open request ${r.id}`} onClick={() => setOpenId(r.id)} onKeyDown={(e) => e.key === "Enter" && setOpenId(r.id)}>
                    <td className="nowrap">{Format.dateTime(r.at)}</td>
                    <td className="nowrap">{r.bot_name ?? Format.dash}</td>
                    <td>{r.kind === "security" ? <Badge tone="bad">{sentence(r.event)}</Badge> : <LabelBadge label={r.label} details={r.details} />}</td>
                    <td className="cell-text">{Format.truncate(r.message, 90)}</td>
                    <td className="mono">{r.ip ?? Format.shortId(r.ip_hash)}</td>
                    <td>{r.country ?? Format.dash}</td>
                    <td className="num">{r.score_delta || ""}</td>
                    <td>{sentence(r.outcome)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <LoadMore hasMore={list.hasMore} loading={list.loadingMore} onClick={list.loadMore} />
        </Card>
      )}
      {openId !== null && <RequestDrawer id={openId} onClose={() => setOpenId(null)} />}
    </>
  );
}

export function RequestDrawer({ id, onClose }: { id: number; onClose: () => void }) {
  const api = useApi();
  const q = useQuery({ queryKey: ["request", id], queryFn: () => api.request(id) });
  const r = q.data;
  return (
    <Drawer title={`Request #${id}`} onClose={onClose}>
      <ErrorNote error={q.error} />
      {q.isPending && <Loading label="Loading request" />}
      {r && (
        <div className="stack">
          <dl className="kv">
            <dt>Time</dt><dd>{Format.dateTime(r.at)}</dd>
            <dt>Bot</dt><dd>{r.bot_name ?? Format.dash}</dd>
            <dt>Reply type</dt><dd>{r.kind === "security" ? <Badge tone="bad">{sentence(r.event)}</Badge> : <LabelBadge label={r.label} details={r.details} />}</dd>
            <dt>Outcome</dt><dd>{sentence(r.outcome)}</dd>
            <dt>IP address</dt>
            <dd>
              <span className="mono">{r.ip ?? Format.dash}</span>
              <IpReputation ip={r.ip} />
            </dd>
            <dt>IP hash</dt><dd className="mono">{r.ip_hash}</dd>
            <dt>Country</dt><dd>{r.country ?? Format.dash}</dd>
            <dt>Session</dt><dd className="mono">{r.session_id ?? Format.dash}</dd>
            <dt>Score change</dt><dd>{r.score_delta}</dd>
            <dt>Tokens</dt><dd>{Format.int(r.totals.input_tokens)} in / {Format.int(r.totals.output_tokens)} out</dd>
            <dt>Cost</dt><dd>{Format.usd(r.totals.cost_usd)}</dd>
            <dt>Latency</dt><dd>{Format.ms(r.totals.latency_ms)}</dd>
          </dl>
          <div>
            <h3>Visitor message</h3>
            <div className="pre-wrap">{r.message ?? Format.dash}</div>
          </div>
          <div>
            <h3>Reply</h3>
            <div className="pre-wrap">{r.reply ?? Format.dash}</div>
          </div>
          <div>
            <h3>Searches, passages, images and checks (raw)</h3>
            <Json value={r.details} />
          </div>
          <div>
            <h3>Usage per stage</h3>
            <UsageTable stages={r.usage} totals={r.totals} />
          </div>
        </div>
      )}
    </Drawer>
  );
}
