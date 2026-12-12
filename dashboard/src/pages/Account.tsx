import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useApi, useAuth } from "../app/context";
import { AccessMatrix } from "../components/access";
import { Badge, Banner, ErrorNote, FormSection, PageHead, TextField } from "../components/ui";
import type { TotpSetup } from "../api/types";
import { Access, UserForm } from "../lib/access";
import { QrCode } from "./Login";

/** The signed-in user's own page: what they can do, their password and two-factor. Open to every role. */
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
        <TwoFactor />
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

/** Set up two-factor after skipping it at sign-in, or turn it off when it is not required. */
function TwoFactor() {
  const api = useApi();
  const { admin, refresh } = useAuth();
  const [setup, setSetup] = useState<TotpSetup | null>(null);
  const [code, setCode] = useState("");
  const codeOk = /^\d{6}$/.test(code);
  const done = () => { setSetup(null); setCode(""); void refresh(); };
  const start = useMutation({ mutationFn: () => api.startEnrolment(), onSuccess: (s) => { setCode(""); setSetup(s); } });
  const confirm = useMutation({ mutationFn: () => api.confirmEnrolment(code), onSuccess: done, onError: () => setCode("") });
  const disable = useMutation({ mutationFn: () => api.disableTotp(code), onSuccess: done, onError: () => setCode("") });
  if (!admin) return null;
  const enrolled = admin.totp_enrolled;
  const codeField = (
    <TextField label="6-digit code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(v) => setCode(v.replace(/\D/g, ""))} error={code && !codeOk ? "Enter exactly 6 digits." : undefined} />
  );
  return (
    <FormSection
      title="Two-factor sign-in"
      description={
        <>
          {enrolled ? <Badge tone="ok">On</Badge> : <Badge tone="warn">Off</Badge>} A code from an authenticator app at every sign-in, on top of your password.
          {admin.totp_enforced && " It is required for your account."}
          {enrolled && <> Make recovery codes and see where you are signed in under <Link to="/security">Access and security</Link>.</>}
        </>
      }
    >
      {!enrolled && !setup && (
        <div className="row">
          <button type="button" className="primary" disabled={start.isPending} onClick={() => start.mutate()}>Set up two-factor</button>
        </div>
      )}
      {!enrolled && setup && (
        <form className="stack" onSubmit={(e) => { e.preventDefault(); if (codeOk) confirm.mutate(); }}>
          <p className="hint">Scan the code with an authenticator app, then enter the 6-digit code it shows. Your other sessions are signed out.</p>
          <QrCode text={setup.otpauth_uri} />
          <div className="hint">Cannot scan? Enter this key by hand:</div>
          <code className="secret">{setup.secret}</code>
          {codeField}
          <div className="row">
            <button className="primary" type="submit" disabled={!codeOk || confirm.isPending}>Turn on two-factor</button>
            <button type="button" onClick={() => { setSetup(null); setCode(""); }}>Cancel</button>
          </div>
        </form>
      )}
      {enrolled && admin.totp_enforced && <p className="hint">It cannot be turned off here. If you lose your authenticator, ask someone who manages users to reset it.</p>}
      {enrolled && !admin.totp_enforced && (
        <form className="stack" onSubmit={(e) => { e.preventDefault(); if (codeOk) disable.mutate(); }}>
          <p className="hint">To turn it off, enter a current code. Your other sessions are signed out.</p>
          {codeField}
          <div className="row">
            <button className="danger" type="submit" disabled={!codeOk || disable.isPending}>Turn off two-factor</button>
          </div>
        </form>
      )}
      <ErrorNote error={start.error ?? confirm.error ?? disable.error} />
    </FormSection>
  );
}
