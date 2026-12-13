import { useMutation } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useApi, useAuth } from "../app/context";
import { AccessMatrix } from "../components/access";
import { Badge, Banner, ErrorNote, FormSection, PageHead, TextField } from "../components/ui";
import type { TotpSetup } from "../api/types";
import { Access, UserForm } from "../lib/access";
import { ApiError } from "../api/client";
import { ProblemNote, QrCode, tryAgain, type Problem } from "./Login";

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

/**
 * Plain words for a refused account change. `field` is set when the fix belongs on one field;
 * `lockedFor` is how many seconds the server refuses further tries.
 */
export function accountProblem(error: unknown, what: "password" | "code"): (Problem & { field?: string; lockedFor?: number }) | null {
  if (!(error instanceof ApiError)) return null;
  if (error.status === 429) {
    return {
      title: what === "password" ? "Too many wrong passwords, so password changes are locked for now." : "Too many wrong codes, so two-factor changes are locked for now.",
      detail: tryAgain(error.retryAfter),
      lockedFor: error.retryAfter ?? undefined,
    };
  }
  if (error.code === "invalid_credentials") return { title: "Your current password is not right.", field: "That is not your current password." };
  if (error.code === "invalid_code") return { title: "That code did not work.", detail: "Codes change every 30 seconds. Enter the one your app shows now." };
  if (error.status === 0) return { title: "Cannot reach the console's server.", detail: "Check your connection, then try again. Nothing was changed." };
  return null;
}

/** Disables a form while the server refuses tries; clears itself when the lock ends. */
function useLock(problem: { lockedFor?: number } | null): boolean {
  const [lockSeconds, setLockSeconds] = useState<number | null>(null);
  const [seen, setSeen] = useState<typeof problem>(null);
  if (problem !== seen) {
    setSeen(problem);
    if (problem?.lockedFor) setLockSeconds(problem.lockedFor);
  }
  useEffect(() => {
    if (lockSeconds === null) return;
    const timer = window.setTimeout(() => setLockSeconds(null), lockSeconds * 1000);
    return () => window.clearTimeout(timer);
  }, [lockSeconds]);
  return lockSeconds !== null;
}

/** Shows a known problem in plain words, or the generic API error note. */
function Trouble({ error, problem }: { error: unknown; problem: Problem | null }) {
  return problem ? <ProblemNote problem={problem} /> : <ErrorNote error={error} />;
}

function ChangePassword() {
  const api = useApi();
  const { refresh } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const problem = UserForm.passwordProblem(next) ?? (next && next === current ? "Choose a password different from your current one." : null);
  const mismatch = again !== "" && again !== next;
  const change = useMutation({
    // Called with skipAuthRedirect: a wrong current password is a 401 that must not end the session.
    mutationFn: () => api.client.post<void>("/auth/password", { current_password: current, new_password: next }, { skipAuthRedirect: true }),
    onSuccess: () => {
      setCurrent("");
      setNext("");
      setAgain("");
    },
    onError: (e) => {
      setCurrent("");
      // Any other 401 means the session itself ended: read /auth/me again, which signs out.
      if (e instanceof ApiError && e.status === 401 && e.code !== "invalid_credentials") void refresh();
    },
  });
  const trouble = useMemo(() => accountProblem(change.error, "password"), [change.error]);
  const locked = useLock(trouble);
  const ready = !!current && !problem && !mismatch && !!again && !locked;
  return (
    <FormSection title="Change your password" description="12 to 256 characters. Your other sessions are signed out.">
      <form className="stack" noValidate onSubmit={(e) => { e.preventDefault(); if (ready) change.mutate(); }}>
        <TextField
          label="Current password"
          type="password"
          autoComplete="current-password"
          value={current}
          onChange={(v) => { setCurrent(v); if (trouble?.field) change.reset(); }}
          maxLength={256}
          error={trouble?.field}
        />
        <TextField label="New password" type="password" autoComplete="new-password" value={next} onChange={setNext} maxLength={256} error={next ? problem ?? undefined : undefined} />
        <TextField label="Repeat new password" type="password" autoComplete="new-password" value={again} onChange={setAgain} maxLength={256} error={mismatch ? "Does not match." : undefined} />
        <div className="row">
          <button className="primary" type="submit" disabled={!ready || change.isPending}>
            {change.isPending ? "Changing…" : "Change password"}
          </button>
        </div>
      </form>
      {change.isSuccess && <Banner tone="ok">Password changed. Your other sessions were signed out.</Banner>}
      {change.isError && <Trouble error={change.error} problem={trouble} />}
    </FormSection>
  );
}

/** Set up two-factor after skipping it at sign-in, or turn it off when it is not required. */
function TwoFactor() {
  const api = useApi();
  const { admin, refresh, recoveryCodesLeft } = useAuth();
  const [setup, setSetup] = useState<TotpSetup | null>(null);
  const [code, setCode] = useState("");
  const codeOk = /^\d{6}$/.test(code);
  const done = () => { setSetup(null); setCode(""); void refresh(); };
  const start = useMutation({ mutationFn: () => api.startEnrolment(), onSuccess: (s) => { setCode(""); setSetup(s); } });
  const confirm = useMutation({ mutationFn: () => api.confirmEnrolment(code), onSuccess: done, onError: () => setCode("") });
  const disable = useMutation({ mutationFn: () => api.disableTotp(code), onSuccess: done, onError: () => setCode("") });
  const error = start.error ?? confirm.error ?? disable.error;
  const trouble = useMemo(() => accountProblem(error, "code"), [error]);
  const locked = useLock(trouble);
  if (!admin) return null;
  const enrolled = admin.totp_enrolled;
  const codeField = (
    <TextField label="6-digit code" inputMode="numeric" autoComplete="one-time-code" pattern="\d{6}" maxLength={6} value={code} onChange={(v) => setCode(v.replace(/\D/g, ""))} error={code && !codeOk ? "Enter exactly 6 digits." : undefined} />
  );
  const codesLeft =
    recoveryCodesLeft === 0 ? "No recovery codes yet." : `${recoveryCodesLeft} recovery ${recoveryCodesLeft === 1 ? "code" : "codes"} left.`;
  return (
    <FormSection
      title="Two-factor sign-in"
      description={
        <>
          {enrolled ? <Badge tone="ok">On</Badge> : <Badge tone="warn">Off</Badge>} A code from an authenticator app at every sign-in, on top of your password.
          {admin.totp_enforced && " It is required for your account."}
          {enrolled && (
            <>
              {" "}
              {codesLeft} Make recovery codes and see where you are signed in under <Link to="/security">Access and security</Link>.
            </>
          )}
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
            <button className="primary" type="submit" disabled={!codeOk || confirm.isPending || locked}>Turn on two-factor</button>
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
            <button className="danger" type="submit" disabled={!codeOk || disable.isPending || locked}>Turn off two-factor</button>
          </div>
        </form>
      )}
      <Trouble error={error} problem={trouble} />
    </FormSection>
  );
}
