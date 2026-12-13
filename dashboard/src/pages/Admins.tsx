import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { AREAS, ROLES, type Admin } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { AccessMatrix, ReadOnlyNote } from "../components/access";
import { Badge, Banner, Card, ConfirmButton, Drawer, Empty, ErrorNote, Field, FormSection, Loading, Modal, PageHead, Segmented, TextField, Toggle } from "../components/ui";
import { Access, UserForm, UserRules, type UserDraft } from "../lib/access";
import { Format } from "../lib/format";
import "../styles/pages.css";

type Open = { kind: "create" } | { kind: "edit"; id: string } | null;

/** Users and access: who can sign in, with which role, and what each area allows. */
export function AdminsPage() {
  const api = useApi();
  const qc = useQueryClient();
  const { admin: me } = useAuth();
  const q = useQuery({ queryKey: ["admins"], queryFn: () => api.admins() });
  const users = useMemo(() => q.data?.items ?? [], [q.data]);
  const rules = useMemo(() => new UserRules(me, users), [me, users]);
  const [open, setOpen] = useState<Open>(null);
  const [deleting, setDeleting] = useState<Admin | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const finish = (message: string) => {
    setOpen(null);
    setDeleting(null);
    setDone(message);
    void qc.invalidateQueries({ queryKey: ["admins"] });
  };
  const editing = open?.kind === "edit" ? users.find((u) => u.id === open.id) : undefined;
  // One dialog at a time: the confirm replaces the drawer.
  const askDelete = (u: Admin) => {
    setOpen(null);
    setDeleting(u);
  };

  return (
    <>
      <PageHead title="Users" subtitle="Who can sign in to this dashboard, and what each person can see or change.">
        {rules.canManage && (
          <button type="button" className="primary" onClick={() => { setDone(null); setOpen({ kind: "create" }); }}>
            Add user
          </button>
        )}
      </PageHead>
      {!rules.canManage && <ReadOnlyNote area="users" />}
      {done && <Banner tone="ok">{done}</Banner>}
      <AccessRules />
      <ErrorNote error={q.error} />
      {q.isPending && <Loading label="Loading users" />}
      {q.data && users.length === 0 && (
        <Empty action={rules.canManage ? <button type="button" className="small primary" onClick={() => { setDone(null); setOpen({ kind: "create" }); }}>Add user</button> : undefined}>
          No users to show. Add someone to share the work, and give them only the access they need.
        </Empty>
      )}
      {users.length > 0 && (
        <Card>
          <div className="table-wrap">
            <table className="stack-table">
              <thead>
                <tr><th>Email</th><th>Role</th><th>Status</th><th>Two-factor</th><th>Added</th><th><span className="sr-only">Actions</span></th></tr>
              </thead>
              <tbody>
                {users.map((u) => {
                  const role = Access.role(u.role);
                  const locked = rules.lockReason(u) !== null;
                  return (
                    <tr key={u.id}>
                      <td className="cell-text" title={u.email} data-label="Email">
                        {u.email} {rules.isSelf(u) && <Badge tone="info">You</Badge>}
                      </td>
                      <td data-label="Role"><Badge tone={role === "owner" ? "info" : ""}>{Access.roleInfo[role].label}</Badge></td>
                      <td data-label="Status">{u.is_active ? <Badge tone="ok">Can sign in</Badge> : <Badge>Switched off</Badge>}</td>
                      <td data-label="Two-factor">
                        {u.totp_enrolled ? <Badge tone="ok">Set up</Badge> : <Badge tone={u.totp_enforced ? "bad" : "warn"}>Not set up</Badge>}{" "}
                        {u.totp_enforced ? <Badge tone="info">required</Badge> : <Badge>optional</Badge>}
                      </td>
                      <td data-label="Added">{Format.dateTime(u.created_at)}</td>
                      <td className="cell-action">
                        <button type="button" className="small" aria-label={`${locked ? "View" : "Edit"} ${u.email}`} onClick={() => { setDone(null); setOpen({ kind: "edit", id: u.id }); }}>
                          {locked ? "View" : "Edit"}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      <p className="hint section-note">
        To change your own password, go to <Link to="/account">Your account</Link>.
      </p>
      {open?.kind === "create" && <UserDrawer rules={rules} onClose={() => setOpen(null)} onSaved={finish} onDelete={askDelete} />}
      {editing && <UserDrawer key={editing.id} user={editing} rules={rules} onClose={() => setOpen(null)} onSaved={finish} onDelete={askDelete} />}
      {deleting && <DeleteUser user={deleting} onClose={() => setDeleting(null)} onDeleted={finish} />}
    </>
  );
}

/** The server's rules, said up front so nobody is surprised by a refused save. */
function AccessRules() {
  return (
    <Card title="How access works">
      <ul className="stack tight">
        <li>Each person has a role. Owner, editor and viewer are presets; custom lets you set no access, view or edit for each area.</li>
        <li>Nobody can change their own role, access or status.</li>
        <li>There is always at least one active owner: the last one cannot be given another role, switched off or deleted.</li>
        <li>Only owners can add or manage owners. Everyone else can only manage people with no more access than they have, and cannot give more access than they have.</li>
        <li>Saving a change to someone's role, access, password or status signs them out everywhere.</li>
        <li>Two-factor sign-in is optional unless you require it for a person here, or for everyone under Settings. Requiring it of someone who has not set it up signs them out; they set it up at their next sign-in. Who may change it follows the same rules as access.</li>
      </ul>
      <details>
        <summary>Compare the preset roles</summary>
        <div className="table-wrap">
          <table className="matrix">
            <caption className="sr-only">Access each preset role gives</caption>
            <thead>
              <tr>
                <th scope="col">Area</th>
                {ROLES.filter((r) => r !== "custom").map((r) => <th scope="col" key={r}>{Access.roleInfo[r].label}</th>)}
              </tr>
            </thead>
            <tbody>
              {AREAS.map((a) => (
                <tr key={a}>
                  <th scope="row">{Access.areaInfo[a].label}</th>
                  {(["owner", "editor", "viewer"] as const).map((r) => <td key={r}>{Access.levelInfo[Access.presets[r][a]]}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </Card>
  );
}

/** Add a user (no `user`) or edit one. Controls the rules forbid are disabled with the reason next to them. */
function UserDrawer({ user, rules, onClose, onSaved, onDelete }: { user?: Admin; rules: UserRules; onClose: () => void; onSaved: (message: string) => void; onDelete: (u: Admin) => void }) {
  const api = useApi();
  const formId = useId();
  const [d, setD] = useState<UserDraft>(() => {
    if (user) return UserForm.fromUser(user);
    // Start from the viewer preset, or from nothing when even that is more than the manager has.
    return rules.roleBlock("viewer") ? { ...UserForm.blank(), role: "custom", permissions: { ...Access.none.permissions } } : UserForm.blank();
  });
  const lock = user ? rules.lockReason(user) : rules.canManage ? null : "You can see users but not change them.";
  const lastOwner = !!user && rules.isLastActiveOwner(user);
  const removal = user ? rules.removalBlock(user) : null;
  const patch = user ? UserForm.toPatch(d, user) : null;

  const emailProblem = user ? null : UserForm.emailProblem(d.email);
  const passwordProblem = d.password || !user ? UserForm.passwordProblem(d.password) : null;
  const grantProblem = rules.mine.includes(d.permissions) ? null : "You cannot give more access than you have.";
  const blockedRoles = ROLES.filter((r) => r !== d.role).map((r) => [r, rules.roleBlock(r, user)] as const).filter(([, why]) => why);
  const accessLocked = !!lock || lastOwner;

  const save = useMutation({
    mutationFn: async () => {
      if (!user) return api.createAdmin(UserForm.toCreate(d));
      return api.updateAdmin(user.id, patch!);
    },
    onSuccess: () => {
      if (!user) return onSaved(`Added ${d.email.trim()}. ${d.totpRequired ? "They must set up two-factor sign-in the first time they log in." : "They are offered two-factor sign-in the first time they log in, and may skip it."}`);
      onSaved(UserForm.endsSessions(patch!, user) ? `Saved. ${user.email} was signed out and has to sign in again.` : "Saved.");
    },
  });
  const resetTotp = useMutation({ mutationFn: () => api.resetTotp(user!.id), onSuccess: () => onSaved(`Two-factor reset for ${user!.email}. They set it up again at their next sign-in.`) });

  const nothingToSave = !!patch && Object.keys(patch).length === 0;
  const canSave = !lock && !emailProblem && !passwordProblem && !grantProblem && !nothingToSave && !save.isPending;

  return (
    <Drawer
      title={user ? (lock ? "User" : "Edit user") : "Add user"}
      onClose={onClose}
      footer={
        <>
          {patch && UserForm.endsSessions(patch, user) && <span className="hint grow">Saving signs {user!.email} out everywhere.</span>}
          <button type="button" onClick={onClose}>{lock ? "Close" : "Cancel"}</button>
          {!lock && (
            <button type="submit" form={formId} className="primary" disabled={!canSave}>
              {save.isPending ? "Saving…" : user ? "Save changes" : "Add user"}
            </button>
          )}
        </>
      }
    >
      <form id={formId} className="stack" onSubmit={(e) => { e.preventDefault(); if (canSave) save.mutate(); }}>
        {lock && <Banner tone="info">{lock}</Banner>}
        {!lock && lastOwner && <Banner tone="info">This is the only active owner. There must always be at least one, so their role, access and status are fixed until another owner exists.</Banner>}
        {user ? (
          <dl className="kv compact">
            <dt>Email</dt><dd className="cell-text">{user.email}</dd>
            <dt>Two-factor</dt><dd>{user.totp_enrolled ? "Set up" : "Not set up yet"}{user.totp_enforced ? " (required)" : " (optional)"}</dd>
            <dt>Added</dt><dd>{Format.dateTime(user.created_at)}</dd>
          </dl>
        ) : (
          <>
            <TextField label="Email" type="email" autoComplete="off" value={d.email} onChange={(email) => setD({ ...d, email })} maxLength={254} error={d.email && emailProblem ? emailProblem : undefined} />
            <TextField label="Password" type="password" autoComplete="new-password" value={d.password} onChange={(password) => setD({ ...d, password })} maxLength={256} hint="12 to 256 characters. Share it with them safely." error={d.password && passwordProblem ? passwordProblem : undefined} />
            <Toggle label="Require two-factor sign-in" checked={d.totpRequired} onChange={(totpRequired) => setD({ ...d, totpRequired })} hint="On: they must set it up at their first sign-in. Off: it is offered, and they may skip it." />
          </>
        )}

        <FormSection title="Role and access" description="Presets fill the table. Change any cell to switch to a custom role.">
          <Field label="Role" hint={Access.roleInfo[d.role].summary}>
            {({ labelId }) => (
              <Segmented
                labelledBy={labelId}
                value={d.role}
                onChange={(role) => setD(UserForm.withRole(d, role))}
                options={ROLES.map((r) => ({ value: r, label: Access.roleInfo[r].label, disabled: r !== d.role && (accessLocked || !!rules.roleBlock(r, user)) }))}
              />
            )}
          </Field>
          {!lock && !lastOwner && blockedRoles.length > 0 && (
            <ul className="hint">
              {blockedRoles.map(([r, why]) => <li key={r}>{Access.roleInfo[r].label}: {why}</li>)}
            </ul>
          )}
          <AccessMatrix
            caption={`Access for ${user?.email ?? "the new user"}`}
            value={d.permissions}
            onChange={accessLocked ? undefined : (area, level) => setD(UserForm.withLevel(d, area, level))}
            allowed={(area, level) => rules.mayGrant(area, level)}
          />
          {!lock && !rules.mine.isOwner && <p className="hint">Levels above your own access are disabled.</p>}
          {grantProblem && !lock && <p className="err">{grantProblem}</p>}
        </FormSection>

        {user && (
          <FormSection title="Sign-in">
            <Toggle
              label="Can sign in"
              checked={d.isActive}
              disabled={!!lock || (d.isActive && !!removal)}
              onChange={(isActive) => setD({ ...d, isActive })}
              hint={!lock && removal ? removal : "Switching this off signs them out at once. Their history stays."}
            />
            <Toggle
              label="Require two-factor sign-in"
              checked={d.totpRequired}
              disabled={!!lock}
              onChange={(totpRequired) => setD({ ...d, totpRequired })}
              hint={user.totp_enforced && !user.totp_required ? "Already required for everyone under Settings." : "They cannot skip it at sign-in or turn it off themselves."}
            />
            {!lock && (
              <>
                <TextField label="New password" type="password" autoComplete="new-password" value={d.password} onChange={(password) => setD({ ...d, password })} maxLength={256} hint="Leave empty to keep the current one." error={d.password && passwordProblem ? passwordProblem : undefined} />
                <div className="row">
                  <ConfirmButton className="small" label="Reset two-factor" confirmLabel="Confirm reset" disabled={resetTotp.isPending} onConfirm={() => resetTotp.mutate()} />
                  <span className="hint">They set it up again at their next sign-in, and are signed out now.</span>
                </div>
                <ErrorNote error={resetTotp.error} />
              </>
            )}
          </FormSection>
        )}

        {user && !lock && (
          <FormSection title="Delete">
            <div className="row">
              <button type="button" className="danger small" disabled={!!removal} onClick={() => onDelete(user)}>Delete user</button>
              {removal && <span className="hint">{removal}</span>}
            </div>
          </FormSection>
        )}
        <ErrorNote error={save.error} />
      </form>
    </Drawer>
  );
}

function DeleteUser({ user, onClose, onDeleted }: { user: Admin; onClose: () => void; onDeleted: (message: string) => void }) {
  const api = useApi();
  const remove = useMutation({ mutationFn: () => api.deleteAdmin(user.id), onSuccess: () => onDeleted(`Deleted ${user.email}.`) });
  return (
    <Modal
      title="Delete user"
      onClose={onClose}
      footer={
        <>
          <button type="button" onClick={onClose}>Cancel</button>
          <button type="button" className="danger" disabled={remove.isPending} onClick={() => remove.mutate()}>Delete user</button>
        </>
      }
    >
      <p>
        Delete <strong className="cell-text">{user.email}</strong>? They are signed out at once and cannot sign in again. Their past actions stay in the audit log. This cannot be undone.
      </p>
      <ErrorNote error={remove.error} />
    </Modal>
  );
}
