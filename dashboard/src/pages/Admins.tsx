import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useApi, useAuth } from "../app/context";
import { Badge, Banner, Card, ConfirmButton, ErrorNote, Loading, PageHead, TextField } from "../components/ui";
import { Format } from "../lib/format";

/** Password rule shared with the server: 12 to 256 characters. */
export function passwordProblem(pw: string): string | null {
  if (pw.length < 12) return "At least 12 characters.";
  if (pw.length > 256) return "At most 256 characters.";
  return null;
}

export function AdminsPage() {
  const api = useApi();
  const qc = useQueryClient();
  const { admin: me } = useAuth();
  const q = useQuery({ queryKey: ["admins"], queryFn: () => api.admins() });
  const refresh = () => qc.invalidateQueries({ queryKey: ["admins"] });
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const emailOk = /^\S+@\S+\.\S+$/.test(email.trim()) && email.length <= 254;
  const pwProblem = passwordProblem(password);
  const create = useMutation({ mutationFn: () => api.createAdmin(email.trim(), password), onSuccess: () => { setEmail(""); setPassword(""); void refresh(); } });
  const toggle = useMutation({ mutationFn: (a: { id: string; is_active: boolean }) => api.updateAdmin(a.id, { is_active: !a.is_active }), onSuccess: refresh });
  const reset = useMutation({ mutationFn: (id: string) => api.resetTotp(id), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (id: string) => api.deleteAdmin(id), onSuccess: refresh });
  return (
    <>
      <PageHead title="Admins" subtitle="Everyone who can sign in to this dashboard." />
      <ErrorNote error={q.error || toggle.error || reset.error || remove.error} />
      {q.isPending && <Loading />}
      {q.data && (
        <Card>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Email</th><th>Status</th><th>Two-factor</th><th>Created</th><th /></tr></thead>
              <tbody>
                {q.data.items.map((a) => (
                  <tr key={a.id}>
                    <td>{a.email} {a.id === me?.id && <Badge tone="info">you</Badge>}</td>
                    <td>{a.is_active ? <Badge tone="ok">active</Badge> : <Badge>disabled</Badge>}</td>
                    <td>{a.totp_enrolled ? <Badge tone="ok">enrolled</Badge> : <Badge tone="warn">not yet</Badge>}</td>
                    <td>{Format.dateTime(a.created_at)}</td>
                    <td>
                      {a.id !== me?.id && (
                        <div className="row">
                          <button className="small" onClick={() => toggle.mutate(a)}>{a.is_active ? "Disable" : "Enable"}</button>
                          <ConfirmButton label="Reset 2FA" confirmLabel="Confirm reset" onConfirm={() => reset.mutate(a.id)} />
                          <ConfirmButton label="Delete" confirmLabel="Confirm delete" onConfirm={() => remove.mutate(a.id)} />
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      <Card title="Add an admin">
        <form className="row" style={{ alignItems: "flex-start" }} onSubmit={(e) => { e.preventDefault(); if (emailOk && !pwProblem) create.mutate(); }}>
          <TextField label="Email" type="email" autoComplete="off" value={email} onChange={setEmail} maxLength={254} />
          <TextField label="Initial password" type="password" autoComplete="new-password" value={password} onChange={setPassword} maxLength={256} error={password ? pwProblem ?? undefined : undefined} />
          <button className="primary" type="submit" disabled={!emailOk || !!pwProblem || create.isPending} style={{ marginTop: 20 }}>Add admin</button>
        </form>
        <div className="hint">Two-factor sign-in is set up the first time they log in.</div>
        <ErrorNote error={create.error} />
      </Card>
      <ChangePassword />
    </>
  );
}

function ChangePassword() {
  const api = useApi();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const problem = passwordProblem(next);
  const mismatch = again !== "" && again !== next;
  const change = useMutation({ mutationFn: () => api.changePassword(current, next), onSuccess: () => { setCurrent(""); setNext(""); setAgain(""); } });
  return (
    <Card title="Change your password">
      <form className="row" style={{ alignItems: "flex-start" }} onSubmit={(e) => { e.preventDefault(); if (current && !problem && !mismatch && again) change.mutate(); }}>
        <TextField label="Current password" type="password" autoComplete="current-password" value={current} onChange={setCurrent} maxLength={256} />
        <TextField label="New password" type="password" autoComplete="new-password" value={next} onChange={setNext} maxLength={256} error={next ? problem ?? undefined : undefined} />
        <TextField label="Repeat new password" type="password" autoComplete="new-password" value={again} onChange={setAgain} maxLength={256} error={mismatch ? "Does not match." : undefined} />
        <button className="primary" type="submit" disabled={!current || !!problem || mismatch || !again || change.isPending} style={{ marginTop: 20 }}>Change password</button>
      </form>
      {change.isSuccess && <Banner tone="ok">Password changed. Your other sessions were signed out.</Banner>}
      <ErrorNote error={change.error} />
    </Card>
  );
}
