import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useApi, useAuth } from "../app/context";
import { AccessMatrix } from "../components/access";
import { Badge, Banner, ErrorNote, FormSection, PageHead, TextField } from "../components/ui";
import { Access, UserForm } from "../lib/access";

/** The signed-in user's own page: what they can do, and their password. Open to every role. */
export function AccountPage() {
  const { admin, access } = useAuth();
  return (
    <>
      <PageHead title="Your account" subtitle={admin?.email} />
      <div className="sections">
        <FormSection
          title="Your access"
          description={
            <>
              Set by an owner or someone who manages users. <Badge tone="info">{Access.roleInfo[access.role].label}</Badge> {Access.roleInfo[access.role].summary}
            </>
          }
        >
          <AccessMatrix value={access.permissions} caption="Your access per area" />
        </FormSection>
        <ChangePassword />
      </div>
    </>
  );
}

function ChangePassword() {
  const api = useApi();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const problem = UserForm.passwordProblem(next);
  const mismatch = again !== "" && again !== next;
  const change = useMutation({ mutationFn: () => api.changePassword(current, next), onSuccess: () => { setCurrent(""); setNext(""); setAgain(""); } });
  const ready = !!current && !problem && !mismatch && !!again;
  return (
    <FormSection title="Change your password" description="12 to 256 characters. Your other sessions are signed out.">
      <form className="stack" onSubmit={(e) => { e.preventDefault(); if (ready) change.mutate(); }}>
        <TextField label="Current password" type="password" autoComplete="current-password" value={current} onChange={setCurrent} maxLength={256} />
        <TextField label="New password" type="password" autoComplete="new-password" value={next} onChange={setNext} maxLength={256} error={next ? problem ?? undefined : undefined} />
        <TextField label="Repeat new password" type="password" autoComplete="new-password" value={again} onChange={setAgain} maxLength={256} error={mismatch ? "Does not match." : undefined} />
        <div className="row">
          <button className="primary" type="submit" disabled={!ready || change.isPending}>Change password</button>
        </div>
      </form>
      {change.isSuccess && <Banner tone="ok">Password changed. Your other sessions were signed out.</Banner>}
      <ErrorNote error={change.error} />
    </FormSection>
  );
}
