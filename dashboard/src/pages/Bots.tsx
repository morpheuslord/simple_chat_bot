import { useQuery } from "@tanstack/react-query";
import { Link, Navigate, Route, Routes, useParams } from "react-router-dom";
import { useApi, useAuth, useBots } from "../app/context";
import { Badge, Card, Empty, ErrorNote, Loading, PageHead } from "../components/ui";
import { BotEditor } from "./bots/BotEditor";
import "../styles/pages.css";

export function BotsPage() {
  return (
    <Routes>
      <Route index element={<BotList />} />
      <Route path="new" element={<NewBot />} />
      <Route path=":id" element={<BotEditorLoader />} />
    </Routes>
  );
}

/** Creating needs edit access to bots; anyone else goes back to the list (once we know who they are). */
function NewBot() {
  const { can, loading } = useAuth();
  if (loading) return <Loading label="Checking your access" />;
  return can("bots", "edit") ? <BotEditor bot={null} /> : <Navigate to="/bots" replace />;
}

function BotList() {
  const { bots, isPending, error } = useBots();
  const { can, loading } = useAuth();
  const canEdit = can("bots", "edit");
  return (
    <>
      <PageHead title="Bots" subtitle="Each bot has its own persona, knowledge, look and limits.">
        {canEdit && (
          <Link className="btn primary" to="/bots/new">
            New bot
          </Link>
        )}
      </PageHead>
      <ErrorNote error={error} />
      {isPending && <Loading label="Loading bots" />}
      {!loading && !isPending && !error && bots.length === 0 && (
        <Empty action={canEdit ? <Link className="btn small primary" to="/bots/new">Create your first bot</Link> : undefined}>
          {canEdit
            ? "You have no bots yet. Create one to give it a persona, knowledge and a chat widget for your site."
            : "There are no bots yet. Someone with edit access to Bots can create the first one."}
        </Empty>
      )}
      {bots.length > 0 && (
        <Card>
          <div className="table-wrap">
            <table className="stack-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Public id</th>
                  <th>Status</th>
                  <th>Allowed sites</th>
                </tr>
              </thead>
              <tbody>
                {bots.map((b) => (
                  <tr key={b.id}>
                    <td data-label="Name">
                      <Link to={`/bots/${b.id}`}>{b.name}</Link>
                    </td>
                    <td className="mono" data-label="Public id">{b.public_id}</td>
                    <td data-label="Status">{b.enabled ? <Badge tone="ok">Enabled</Badge> : <Badge>Disabled</Badge>}</td>
                    <td data-label="Allowed sites">{b.allowed_origins.length === 0 ? <span className="muted">None yet</span> : b.allowed_origins.length}</td>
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

function BotEditorLoader() {
  const { id = "" } = useParams();
  const api = useApi();
  const q = useQuery({ queryKey: ["bot", id], queryFn: () => api.bot(id) });
  if (q.isPending) return <Loading label="Loading bot" />;
  if (q.error || !q.data)
    return (
      <>
        <PageHead title="Bot not available" subtitle="This bot could not be loaded. It may have been deleted, or the server could not be reached." />
        <ErrorNote error={q.error} />
        <div className="row">
          <button type="button" className="small" disabled={q.isFetching} onClick={() => void q.refetch()}>
            {q.isFetching ? "Trying again…" : "Try again"}
          </button>
          <Link className="btn small" to="/bots">Back to bots</Link>
        </div>
      </>
    );
  return <BotEditor key={q.data.id} bot={q.data} />;
}
