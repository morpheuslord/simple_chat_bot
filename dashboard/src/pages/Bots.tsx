import { useQuery } from "@tanstack/react-query";
import { Link, Navigate, Route, Routes, useParams } from "react-router-dom";
import { useApi, useAuth, useBots } from "../app/context";
import { Badge, Card, Empty, ErrorNote, Loading, PageHead } from "../components/ui";
import { BotEditor } from "./bots/BotEditor";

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
  if (loading) return <Loading />;
  return can("bots", "edit") ? <BotEditor bot={null} /> : <Navigate to="/bots" replace />;
}

function BotList() {
  const { bots, isPending, error } = useBots();
  const canEdit = useAuth().can("bots", "edit");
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
      {isPending && <Loading />}
      {!isPending && !error && bots.length === 0 ? (
        <Empty action={canEdit ? <Link to="/bots/new">Create your first bot</Link> : undefined}>No bots yet.</Empty>
      ) : (
        <Card>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Public id</th>
                  <th>Status</th>
                  <th>Origins</th>
                </tr>
              </thead>
              <tbody>
                {bots.map((b) => (
                  <tr key={b.id}>
                    <td>
                      <Link to={`/bots/${b.id}`}>{b.name}</Link>
                    </td>
                    <td className="mono">{b.public_id}</td>
                    <td>{b.enabled ? <Badge tone="ok">enabled</Badge> : <Badge>disabled</Badge>}</td>
                    <td>{b.allowed_origins.length}</td>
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
  if (q.isPending) return <Loading />;
  if (q.error || !q.data) return <ErrorNote error={q.error} />;
  return <BotEditor key={q.data.id} bot={q.data} />;
}
