import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { Ban } from "../api/types";
import { useApi, useAuth, usePagedList } from "../app/context";
import { ReadOnlyNote } from "../components/access";
import { Badge, Card, ConfirmButton, Empty, ErrorNote, LoadMore, Loading, PageHead, Tabs, TextField } from "../components/ui";
import { LabelBadge } from "../components/Trace";
import { Format } from "../lib/format";
import { Network } from "../lib/network";

type Tab = "active" | "past" | "review" | "exempt" | "score";

export function BansPage() {
  const [tab, setTab] = useState<Tab>("active");
  const { can } = useAuth();
  return (
    <>
      <PageHead title="Bans" subtitle="Blocked addresses, permanent-ban review and the exempt list." />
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
        <TextField label="Hours (empty = until lifted)" value={hours} onChange={setHours} inputMode="numeric" error={hoursOk ? undefined : "Whole hours, 1 or more."} />
        <button className="primary" type="submit" disabled={!netOk || !reason.trim() || !hoursOk || ban.isPending}>
          Ban
        </button>
      </form>
      <ErrorNote error={ban.error} />
    </Card>
  );
}

function BanRow({ ban, children }: { ban: Ban; children?: React.ReactNode }) {
  return (
    <tr>
      <td className="mono">{ban.network}</td>
      <td>
        <Badge tone={ban.kind === "permanent" ? "bad" : ban.kind === "manual" ? "info" : "warn"}>{ban.kind}</Badge> {ban.flagged_for_permanent && <Badge tone="warn">flagged</Badge>}
      </td>
      <td className="cell-text" title={ban.reason}>{ban.reason}</td>
      <td>{Format.dateTime(ban.starts_at)}</td>
      <td>{ban.ends_at ? Format.dateTime(ban.ends_at) : ban.lifted_at ? `lifted ${Format.dateTime(ban.lifted_at)}` : "until lifted"}</td>
      <td className="num">{ban.evidence_request_ids.length}</td>
      <td>{children}</td>
    </tr>
  );
}

const BAN_HEAD = (
  <tr>
    <th>Network</th>
    <th>Kind</th>
    <th>Reason</th>
    <th>Starts</th>
    <th>Ends</th>
    <th className="num">Evidence</th>
    <th />
  </tr>
);

function BanTable({ status }: { status: "active" | "past" }) {
  const api = useApi();
  const list = usePagedList<Ban>(["bans", status], (cursor) => api.bans({ status, limit: 50, cursor }));
  const { lift, confirm } = useBanActions();
  const editable = useAuth().can("bans", "edit");
  return (
    <>
      <ErrorNote error={list.error || lift.error || confirm.error} />
      {list.isPending && <Loading />}
      {!list.isPending && list.items.length === 0 && <Empty>{status === "active" ? "No active bans. Addresses are banned automatically when their score crosses the threshold in Settings." : "No past bans."}</Empty>}
      {list.items.length > 0 && (
        <Card>
          <div className="table-wrap">
            <table>
              <thead>{BAN_HEAD}</thead>
              <tbody>
                {list.items.map((b) => (
                  <BanRow key={b.id} ban={b}>
                    {status === "active" && editable && <ConfirmButton label="Unban" confirmLabel="Confirm unban" className="small" onConfirm={() => lift.mutate(b.id)} />}
                  </BanRow>
                ))}
              </tbody>
            </table>
          </div>
          <LoadMore hasMore={list.hasMore} loading={list.loadingMore} onClick={list.loadMore} />
        </Card>
      )}
    </>
  );
}

function ReviewTable() {
  const api = useApi();
  const list = usePagedList<Ban>(["bans", "review"], () => api.permanentReview());
  const { confirm, dismiss } = useBanActions();
  const editable = useAuth().can("bans", "edit");
  return (
    <>
      <p className="hint section-note">
        Addresses with repeated temporary bans. Until you confirm, the 7-day ban applies. Shared addresses (offices, mobile networks) are why this is manual.
      </p>
      <ErrorNote error={list.error || confirm.error || dismiss.error} />
      {list.isPending && <Loading />}
      {!list.isPending && list.items.length === 0 && <Empty>Nothing is waiting for a decision.</Empty>}
      {list.items.length > 0 && (
        <Card>
          <div className="table-wrap">
            <table>
              <thead>{BAN_HEAD}</thead>
              <tbody>
                {list.items.map((b) => (
                  <BanRow key={b.id} ban={b}>
                    {editable && <div className="row">
                      <ConfirmButton label="Make permanent" confirmLabel="Confirm permanent" onConfirm={() => confirm.mutate(b.id)} />
                      <button className="small" onClick={() => dismiss.mutate(b.id)}>Dismiss flag</button>
                    </div>}
                  </BanRow>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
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
        <p className="hint section-note">Exempt addresses are never scored or banned, but are still rate limited and logged.</p>
        <form className="row form-row" onSubmit={(e) => { e.preventDefault(); if (ok) add.mutate(); }}>
          <TextField label="IP or CIDR" value={network} onChange={setNetwork} error={network && !ok ? "Enter an IP or CIDR." : undefined} maxLength={50} />
          <TextField label="Note" value={note} onChange={setNote} maxLength={200} />
          <button className="primary" type="submit" disabled={!ok || add.isPending}>Add</button>
        </form>
        <ErrorNote error={add.error} />
      </Card>}
      <ErrorNote error={q.error || del.error} />
      {q.isPending && <Loading />}
      {q.data && q.data.items.length === 0 && <Empty>No exemptions.</Empty>}
      {q.data && q.data.items.length > 0 && (
        <Card>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Network</th><th>Note</th><th>Added</th><th /></tr></thead>
              <tbody>
                {q.data.items.map((x) => (
                  <tr key={x.id}>
                    <td className="mono">{x.network}</td>
                    <td>{x.note}</td>
                    <td>{Format.dateTime(x.created_at)}</td>
                    <td>{editable && <ConfirmButton label="Remove" confirmLabel="Confirm remove" onConfirm={() => del.mutate(x.id)} />}</td>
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
  return (
    <>
      <form className="row form-row" onSubmit={(e) => { e.preventDefault(); setSubmitted(hash.trim()); }}>
        <TextField label="IP hash (from the Requests log)" className="mono" value={hash} onChange={setHash} maxLength={128} />
        <button className="primary" type="submit" disabled={!/^[0-9a-zA-Z_-]{4,128}$/.test(hash.trim())}>Look up</button>
      </form>
      <ErrorNote error={q.error} />
      {q.isFetching && <Loading />}
      {q.data && (
        <Card title={`Current score: ${q.data.current_score}`}>
          {q.data.events.length === 0 && <Empty>No scoring events for this address.</Empty>}
          {q.data.events.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Time</th><th>Event</th><th className="num">Score</th></tr></thead>
                <tbody>
                  {q.data.events.map((e) => (
                    <tr key={e.id}>
                      <td>{Format.dateTime(e.at)}</td>
                      <td>{e.event ?? <LabelBadge label={e.label} />}</td>
                      <td className="num">+{e.score_delta}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </>
  );
}
