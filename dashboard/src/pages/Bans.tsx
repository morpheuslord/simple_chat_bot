import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { Ban, BanSignal, ScoreHistory } from "../api/types";
import { useApi, useAuth, usePagedList } from "../app/context";
import { ReadOnlyNote } from "../components/access";
import { AreaField, Badge, Card, ConfirmButton, Empty, ErrorNote, LoadMore, Loading, Modal, PageHead, Stat, Tabs, TextField, type Tone } from "../components/ui";
import { IpReputation } from "../components/IpReputation";
import { LabelBadge } from "../components/Trace";
import { Format } from "../lib/format";
import { Network } from "../lib/network";
import { BAN_KIND, banReason, points, SCORE_STATE, SIGNAL_STRENGTH, signalEvent, signalSummary, signalTotals, sentence } from "./copy";
import "../styles/pages.css";

type Tab = "active" | "past" | "review" | "exempt" | "score";

export function BansPage() {
  const [tab, setTab] = useState<Tab>("active");
  const { can } = useAuth();
  return (
    <>
      <PageHead title="Bans" subtitle="Addresses that can no longer chat, bans waiting for your decision, and addresses you never want banned." />
      {can("bans", "edit") ? <ManualBan /> : <ReadOnlyNote area="bans" />}
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "active", label: "Active" },
          { key: "past", label: "Past" },
          { key: "review", label: "Permanent review" },
          { key: "exempt", label: "Exempt list" },
          // Score history reads the request log.
          ...(can("requests", "view") ? [{ key: "score" as const, label: "Score history" }] : []),
        ]}
      />
      {tab === "active" && <BanTable status="active" />}
      {tab === "past" && <BanTable status="past" />}
      {tab === "review" && <ReviewTable />}
      {tab === "exempt" && <Exemptions />}
      {tab === "score" && <ScoreLookup />}
    </>
  );
}

function useBanActions() {
  const api = useApi();
  const qc = useQueryClient();
  const done = () => qc.invalidateQueries({ queryKey: ["bans"] });
  return {
    lift: useMutation({ mutationFn: (id: string) => api.liftBan(id), onSuccess: done }),
    liftMistake: useMutation({
      mutationFn: ({ id, note }: { id: string; note: string }) => api.liftBan(id, { mistake: true, note: note.trim() || null }),
      onSuccess: () => {
        void done();
        // The address's score and signals were cleared too.
        void qc.invalidateQueries({ queryKey: ["score"] });
      },
    }),
    confirm: useMutation({ mutationFn: (id: string) => api.confirmPermanent(id), onSuccess: done }),
    dismiss: useMutation({ mutationFn: (id: string) => api.dismissFlag(id), onSuccess: done }),
  };
}

function ManualBan() {
  const api = useApi();
  const qc = useQueryClient();
  const [network, setNetwork] = useState("");
  const [reason, setReason] = useState("");
  const [hours, setHours] = useState("24");
  const hoursN = Number(hours);
  const hoursOk = hours.trim() === "" || (Number.isInteger(hoursN) && hoursN >= 1 && hoursN <= 87600);
  const netOk = Network.isNetwork(network) && !Network.tooWide(network);
  const ban = useMutation({
    mutationFn: () => api.createBan({ network: network.trim(), reason: reason.trim(), duration_hours: hours.trim() === "" ? null : hoursN }),
    onSuccess: () => {
      setNetwork("");
      setReason("");
      void qc.invalidateQueries({ queryKey: ["bans"] });
    },
  });
  return (
    <Card title="Ban an address">
      <form
        className="row form-row"
        onSubmit={(e) => {
          e.preventDefault();
          if (netOk && reason.trim() && hoursOk) ban.mutate();
        }}
      >
        <TextField label="IP or CIDR" value={network} onChange={setNetwork} placeholder="203.0.113.7 or 203.0.113.0/24" error={network && !netOk ? "Enter an IP or CIDR no wider than /16 (IPv4) or /48 (IPv6)." : undefined} maxLength={50} />
        <TextField label="Reason" value={reason} onChange={setReason} maxLength={300} />
        <TextField label="Hours" value={hours} onChange={setHours} inputMode="numeric" hint="Leave empty to keep the ban until you lift it." error={hoursOk ? undefined : "Enter whole hours, 1 or more."} />
        <button className="primary" type="submit" disabled={!netOk || !reason.trim() || !hoursOk || ban.isPending}>
          Ban
        </button>
      </form>
      <ErrorNote error={ban.error} />
    </Card>
  );
}

const STRENGTH_TONE: Record<BanSignal["strength"], Tone> = { hard: "bad", medium: "warn", soft: "" };

/** Each signal on one line: what happened, how strong, the points it added and when. */
function SignalList({ signals }: { signals: BanSignal[] }) {
  return (
    <ul className="signal-list">
      {signals.map((x, i) => (
        <li key={`${x.at}-${i}`}>
          <Badge tone={STRENGTH_TONE[x.strength]}>{SIGNAL_STRENGTH[x.strength] ?? sentence(x.strength)}</Badge>
          <span>{signalEvent(x.event)}</span>
          <span className="muted">+{points(x.points)} {x.points === 1 ? "point" : "points"} · {Format.dateTime(x.at)}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * The reason, a soft/medium/hard summary and, on request, the signals behind the ban and
 * AbuseIPDB's view of the address. Reputation is only looked up once the details are opened,
 * so a long list of bans does not spend the AbuseIPDB quota, and only for a single address.
 */
function BanWhy({ ban }: { ban: Ban }) {
  const [open, setOpen] = useState(false);
  const signals = ban.signals ?? [];
  const summary = signalSummary(signalTotals(ban));
  const evidence = ban.evidence_request_ids?.length ?? 0;
  const address = useAuth().can("requests", "view") ? Network.singleAddress(ban.network) : null;
  return (
    <div className="ban-why">
      <div className="cell-text" title={ban.reason}>{banReason(ban.reason)}</div>
      <div className="hint">{summary ?? (ban.kind === "manual" ? "Banned by hand" : "No signals recorded")}</div>
      {(signals.length > 0 || evidence > 0 || address) && (
        <details onToggle={(e) => setOpen(e.currentTarget.open)}>
          <summary>{signals.length > 0 ? `Show ${signals.length === 1 ? "the signal" : `${signals.length} signals`}` : evidence > 0 ? "Show evidence" : "Show IP reputation"}</summary>
          {signals.length > 0 && <SignalList signals={signals} />}
          {evidence > 0 && <p className="hint">{evidence === 1 ? "1 linked request" : `${evidence} linked requests`} in the Requests log.</p>}
          {open && <IpReputation ip={address} />}
        </details>
      )}
    </div>
  );
}

function BanEnds({ ban }: { ban: Ban }) {
  if (!ban.lifted_at) return <>{ban.ends_at ? Format.dateTime(ban.ends_at) : "When you lift it"}</>;
  return (
    <>
      Lifted {Format.dateTime(ban.lifted_at)}
      {ban.false_positive && (
        <div>
          <Badge tone="info">Lifted as a mistake</Badge>
          {ban.lift_note && <div className="hint" title={ban.lift_note}>{ban.lift_note}</div>}
        </div>
      )}
    </>
  );
}

function BanRow({ ban, children }: { ban: Ban; children?: React.ReactNode }) {
  return (
    <tr>
      <td className="mono" data-label="Reference">{ban.reference || Format.dash}</td>
      <td className="mono" data-label="Address">{ban.network}</td>
      <td data-label="Type">
        <Badge tone={ban.kind === "permanent" ? "bad" : ban.kind === "manual" ? "info" : "warn"}>{BAN_KIND[ban.kind] ?? sentence(ban.kind)}</Badge> {ban.flagged_for_permanent && <Badge tone="warn">Flagged</Badge>}
      </td>
      <td data-label="Why"><BanWhy ban={ban} /></td>
      <td data-label="Started">{Format.dateTime(ban.starts_at)}</td>
      <td data-label="Ends"><BanEnds ban={ban} /></td>
      <td className="cell-action">{children}</td>
    </tr>
  );
}

const BAN_HEAD = (
  <tr>
    <th>Reference</th>
    <th>Address</th>
    <th>Type</th>
    <th>Why</th>
    <th>Started</th>
    <th>Ends</th>
    <th><span className="sr-only">Actions</span></th>
  </tr>
);

/** Lift a ban and say it should never have happened: clears the score and keeps it out of escalation. */
function MistakeDialog({ ban, pending, error, onClose, onLift }: { ban: Ban; pending: boolean; error: unknown; onClose: () => void; onLift: (note: string) => void }) {
  const [note, setNote] = useState("");
  return (
    <Modal
      title="Lift as a mistake"
      onClose={onClose}
      footer={
        <>
          <button type="button" onClick={onClose}>Cancel</button>
          <button type="button" className="primary" disabled={pending} onClick={() => onLift(note)}>{pending ? "Lifting…" : "Lift as a mistake"}</button>
        </>
      }
    >
      <p>
        <span className="mono">{ban.network}</span>
        {ban.reference && <> (<span className="mono">{ban.reference}</span>)</>} can chat again right away. Its score and signals are cleared, and this ban will not count toward longer bans or a permanent-ban review.
      </p>
      <AreaField label="Note (optional)" hint="Why it was a mistake, for whoever reads this later." value={note} onChange={setNote} rows={3} maxLength={500} />
      <ErrorNote error={error} />
    </Modal>
  );
}

/** Plain lift and "it was a mistake" side by side. */
function LiftActions({ ban, actions, onMistake }: { ban: Ban; actions: ReturnType<typeof useBanActions>; onMistake: (b: Ban) => void }) {
  return (
    <>
      <ConfirmButton label="Lift" confirmLabel="Confirm lift" className="small" disabled={actions.lift.isPending} onConfirm={() => actions.lift.mutate(ban.id)} />
      <button type="button" className="small" disabled={actions.liftMistake.isPending} onClick={() => onMistake(ban)}>Lift — it was a mistake</button>
    </>
  );
}

function BanTable({ status }: { status: "active" | "past" }) {
  const api = useApi();
  const list = usePagedList<Ban>(["bans", status], (cursor) => api.bans({ status, limit: 50, cursor }));
  const actions = useBanActions();
  const { lift, confirm, liftMistake } = actions;
  const [mistakeFor, setMistakeFor] = useState<Ban | null>(null);
  const editable = useAuth().can("bans", "edit");
  return (
    <>
      <ErrorNote error={list.error || lift.error || confirm.error} />
      {list.isPending && <Loading label={status === "active" ? "Loading active bans" : "Loading past bans"} />}
      {!list.isPending && !list.error && list.items.length === 0 && (
        <Empty>
          {status === "active"
            ? "Nobody is banned right now. Addresses are banned automatically when their score crosses the ban threshold in Settings, or you can ban one above."
            : "No bans have ended yet. Lifted and expired bans are kept here for reference."}
        </Empty>
      )}
      {list.items.length > 0 && (
        <Card>
          <div className="table-wrap">
            <table className="stack-table">
              <thead>{BAN_HEAD}</thead>
              <tbody>
                {list.items.map((b) => (
                  <BanRow key={b.id} ban={b}>
                    {status === "active" && editable && <div className="row-actions"><LiftActions ban={b} actions={actions} onMistake={setMistakeFor} /></div>}
                  </BanRow>
                ))}
              </tbody>
            </table>
          </div>
          <LoadMore hasMore={list.hasMore} loading={list.loadingMore} onClick={list.loadMore} />
        </Card>
      )}
      {mistakeFor && (
        <MistakeDialog
          ban={mistakeFor}
          pending={liftMistake.isPending}
          error={liftMistake.error}
          onClose={() => { liftMistake.reset(); setMistakeFor(null); }}
          onLift={(note) => liftMistake.mutate({ id: mistakeFor.id, note }, { onSuccess: () => setMistakeFor(null) })}
        />
      )}
    </>
  );
}

function ReviewTable() {
  const api = useApi();
  const list = usePagedList<Ban>(["bans", "review"], () => api.permanentReview());
  const actions = useBanActions();
  const { confirm, dismiss, liftMistake } = actions;
  const [mistakeFor, setMistakeFor] = useState<Ban | null>(null);
  const editable = useAuth().can("bans", "edit");
  return (
    <>
      <p className="tab-intro">
        These addresses were banned again and again. Until you decide, their current temporary ban applies. This is manual because offices and mobile networks share addresses, and a permanent ban would lock everyone there out.
      </p>
      <ErrorNote error={list.error || confirm.error || dismiss.error} />
      {list.isPending && <Loading label="Loading bans to review" />}
      {!list.isPending && !list.error && list.items.length === 0 && <Empty>Nothing is waiting for your decision. Addresses show up here after repeated temporary bans.</Empty>}
      {list.items.length > 0 && (
        <Card>
          <div className="table-wrap">
            <table className="stack-table">
              <thead>{BAN_HEAD}</thead>
              <tbody>
                {list.items.map((b) => (
                  <BanRow key={b.id} ban={b}>
                    {editable && <div className="row-actions">
                      <ConfirmButton label="Make permanent" confirmLabel="Confirm permanent" className="small" disabled={confirm.isPending} onConfirm={() => confirm.mutate(b.id)} />
                      <button type="button" className="small" disabled={dismiss.isPending} onClick={() => dismiss.mutate(b.id)}>Dismiss flag</button>
                      <button type="button" className="small" disabled={liftMistake.isPending} onClick={() => setMistakeFor(b)}>Lift — it was a mistake</button>
                    </div>}
                  </BanRow>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      {mistakeFor && (
        <MistakeDialog
          ban={mistakeFor}
          pending={liftMistake.isPending}
          error={liftMistake.error}
          onClose={() => { liftMistake.reset(); setMistakeFor(null); }}
          onLift={(note) => liftMistake.mutate({ id: mistakeFor.id, note }, { onSuccess: () => setMistakeFor(null) })}
        />
      )}
    </>
  );
}

function Exemptions() {
  const api = useApi();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["exemptions"], queryFn: () => api.exemptions() });
  const [network, setNetwork] = useState("");
  const [note, setNote] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["exemptions"] });
  const add = useMutation({ mutationFn: () => api.addExemption(network.trim(), note.trim()), onSuccess: () => { setNetwork(""); setNote(""); void refresh(); } });
  const del = useMutation({ mutationFn: (id: string) => api.deleteExemption(id), onSuccess: refresh });
  const ok = Network.isNetwork(network);
  const editable = useAuth().can("bans", "edit");
  return (
    <>
      {editable && <Card title="Exempt an address">
        <p className="hint section-note">Exempt addresses are never scored or banned. They are still rate limited and logged. Use this for your own office or monitoring.</p>
        <form className="row form-row" onSubmit={(e) => { e.preventDefault(); if (ok) add.mutate(); }}>
          <TextField label="IP or CIDR" value={network} onChange={setNetwork} placeholder="10.0.0.0/8" error={network && !ok ? "Enter an IP address such as 203.0.113.7 or a range such as 10.0.0.0/8." : undefined} maxLength={50} />
          <TextField label="Note" value={note} onChange={setNote} maxLength={200} placeholder="Whose address this is" />
          <button className="primary" type="submit" disabled={!ok || add.isPending}>Add</button>
        </form>
        <ErrorNote error={add.error} />
      </Card>}
      <ErrorNote error={q.error || del.error} />
      {q.isPending && <Loading label="Loading exempt addresses" />}
      {q.data && q.data.items.length === 0 && <Empty>{editable ? "No addresses are exempt. Add one above to keep it from ever being banned." : "No addresses are exempt."}</Empty>}
      {q.data && q.data.items.length > 0 && (
        <Card>
          <div className="table-wrap">
            <table className="stack-table">
              <thead><tr><th>Address</th><th>Note</th><th>Added</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {q.data.items.map((x) => (
                  <tr key={x.id}>
                    <td className="mono" data-label="Address">{x.network}</td>
                    <td data-label="Note">{x.note || <span className="muted">{Format.dash}</span>}</td>
                    <td data-label="Added">{Format.dateTime(x.created_at)}</td>
                    <td className="cell-action">{editable && <ConfirmButton label="Remove" confirmLabel="Confirm remove" disabled={del.isPending} onConfirm={() => del.mutate(x.id)} />}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </>
  );
}

function ScoreLookup() {
  const api = useApi();
  const [hash, setHash] = useState("");
  const [submitted, setSubmitted] = useState("");
  const q = useQuery({ queryKey: ["score", submitted], queryFn: () => api.score(submitted), enabled: submitted !== "" });
  const hashOk = /^[0-9a-zA-Z_-]{4,128}$/.test(hash.trim());
  return (
    <>
      <p className="tab-intro">See how an address earned its score. Copy its IP hash from a request in the Requests log.</p>
      <form className="row form-row" onSubmit={(e) => { e.preventDefault(); if (hashOk) setSubmitted(hash.trim()); }}>
        <TextField label="IP hash" className="mono" value={hash} onChange={setHash} maxLength={128} />
        <button className="primary" type="submit" disabled={!hashOk}>Look up</button>
      </form>
      <ErrorNote error={q.error} />
      {q.isFetching && <Loading label="Looking up the score" />}
      {q.data && <ScoreExplain data={q.data} />}
    </>
  );
}

/** The numbers behind a score: why it would or would not ban, then each signal. */
function ScoreExplain({ data }: { data: ScoreHistory }) {
  const score = data.score ?? data.current_score ?? 0;
  const signals = data.signals ?? [];
  const events = data.events ?? [];
  return (
    <Card title={`Current score: ${points(score)}`}>
      {data.state !== undefined && (
        <div className="readouts">
          <Stat label="State" value={SCORE_STATE[data.state] ?? sentence(data.state)} tone={data.state === "ban" ? "bad" : data.state === "throttled" ? "warn" : ""} />
          <Stat label="Hard points" value={points(data.hard_points ?? 0)} hint="Inside the evidence window" />
          <Stat label="Medium events" value={Format.int(data.medium_events ?? 0)} hint="Inside the evidence window" />
          <Stat label="Good replies" value={Format.int(data.good_replies ?? 0)} hint="Normal answers in the last 24 hours" />
          <Stat label="Trusted" value={data.trusted ? "Yes" : "No"} hint={data.trusted ? "Soft and medium points count less" : "Not enough good replies yet"} tone={data.trusted ? "ok" : ""} />
          <Stat label="Signals" value={Format.int(signals.length)} />
        </div>
      )}
      {data.state !== undefined && signals.length === 0 && <Empty>No signals are recorded for this address right now.</Empty>}
      {signals.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Time</th><th>What happened</th><th>Strength</th><th className="num">Points</th></tr></thead>
            <tbody>
              {signals.map((x, i) => (
                <tr key={`${x.at}-${i}`}>
                  <td>{Format.dateTime(x.at)}</td>
                  <td>{signalEvent(x.event)}</td>
                  <td><Badge tone={STRENGTH_TONE[x.strength]}>{SIGNAL_STRENGTH[x.strength] ?? sentence(x.strength)}</Badge></td>
                  <td className="num">+{points(x.points)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data.events !== undefined && data.state === undefined && events.length === 0 && <Empty>Nothing in the stored history added to this address's score.</Empty>}
      {events.length > 0 && (
        <>
          {data.state !== undefined && <h3>Request history</h3>}
          <div className="table-wrap">
            <table>
              <thead><tr><th>Time</th><th>Event</th><th className="num">Score</th></tr></thead>
              <tbody>
                {events.map((e) => (
                  <tr key={e.id}>
                    <td>{Format.dateTime(e.at)}</td>
                    <td>{e.event ? signalEvent(e.event) : <LabelBadge label={e.label} />}</td>
                    <td className="num">+{e.score_delta}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Card>
  );
}
