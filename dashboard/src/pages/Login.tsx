import { useMutation } from "@tanstack/react-query";
import qrcode from "qrcode-generator";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import type { SessionResponse, TotpSetup } from "../api/types";
import { ApiError } from "../api/client";
import { useApi, useAuth } from "../app/context";
import { Banner, BrandLockup, InsecureBanner, OfflineBanner, TextField } from "../components/ui";
import "../styles/login.css";

type Step = "credentials" | "totp" | "setup" | "recovered";
type CodeMode = "app" | "recovery";

/** Draws the otpauth link as an inline SVG QR code. */
export function QrCode({ text }: { text: string }) {
  const svg = useMemo(() => {
    const qr = qrcode(0, "M");
    qr.addData(text);
    qr.make();
    return qr.createDataURL(4, 8);
  }, [text]);
  return <img className="qr" src={svg} alt="QR code to scan with your authenticator app" width={180} height={180} />;
}

/** Recovery codes look like "k7m2-9xqp": two groups of four letters or digits. */
export class RecoveryCode {
  /** Keeps what a code can hold while typing or pasting; letters go lower case. */
  static clean(text: string): string {
    return text.toLowerCase().replace(/[^a-z0-9-]/g, "").slice(0, 9);
  }
  static valid(text: string): boolean {
    return /^[a-z0-9]{4}-?[a-z0-9]{4}$/.test(text);
  }
  /** The form the server issues, with the hyphen. */
  static normal(text: string): string {
    const bare = text.replace(/-/g, "");
    return `${bare.slice(0, 4)}-${bare.slice(4)}`;
  }
}

export interface Problem {
  title: string;
  detail?: string;
  requestId?: string | null;
}

/** "5 minutes" or "40 seconds": how long a lock lasts, rounded up to whole minutes past 90 seconds. */
export function waitLength(seconds: number): string {
  if (seconds >= 90) {
    const minutes = Math.ceil(seconds / 60);
    return `${minutes} minutes`;
  }
  return seconds === 1 ? "1 second" : `${seconds} seconds`;
}

/** When a lock of `seconds` ends, as a clock time in the reader's own zone and format. */
export function waitUntil(seconds: number, now: number = Date.now()): string {
  return new Date(now + seconds * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

/** "Try again in 15 minutes, at 14:32." or a plain wait when the server gave no time. */
export function tryAgain(retryAfter: number | null, now: number = Date.now()): string {
  if (!retryAfter) return "Wait a few minutes, then try again.";
  return retryAfter >= 90 ? `Try again in ${waitLength(retryAfter)}, at ${waitUntil(retryAfter, now)}.` : `Try again in ${waitLength(retryAfter)}.`;
}

/**
 * Plain words for a failed sign-in step: what went wrong and what to do. `expired` means the
 * half-finished sign-in is gone and the person has to start again from the password; `lockedFor`
 * is how many seconds the server refuses further tries.
 */
export function signInProblem(error: unknown, step: Step, mode: CodeMode): Problem & { expired?: boolean; lockedFor?: number } {
  if (!(error instanceof ApiError)) return { title: "Something went wrong.", detail: "Reload the page and try again." };
  if (error.status === 0) return { title: "Cannot reach the console's server.", detail: "Check your connection and that the console is running, then try again." };
  if (error.status === 429) {
    return {
      title: step === "credentials" ? "Too many wrong tries, so sign-in is locked for now." : "Too many wrong codes, so this sign-in is locked for now.",
      detail: tryAgain(error.retryAfter),
      lockedFor: error.retryAfter ?? undefined,
    };
  }
  if (error.code === "invalid_credentials") return { title: "Wrong email or password.", detail: "Check both and try again. Several wrong tries lock sign-in for a while." };
  if (error.code === "invalid_code") {
    return mode === "recovery"
      ? { title: "That recovery code did not work.", detail: "Check it against your saved list. Each code works only once, so try one you have not used." }
      : { title: "That code did not work.", detail: "Codes change every 30 seconds. Enter the one your app shows now, and check that your phone's clock is right." };
  }
  if (error.status === 401 && step !== "credentials") {
    return { title: "This sign-in took too long, so it was cancelled.", detail: "Enter your email and password again.", expired: true };
  }
  if (error.status === 502 || error.status === 503 || error.status === 504) {
    return { title: "The console's server is not answering right now.", detail: "It may be restarting. Wait a moment and try again.", requestId: error.requestId };
  }
  if (error.status >= 500) {
    return { title: "The server ran into a problem.", detail: "Try again in a moment. If it keeps happening, look up the request id in the server logs.", requestId: error.requestId };
  }
  return { title: error.message, requestId: error.requestId };
}

export function ProblemNote({ problem }: { problem: Problem | null }) {
  if (!problem) return null;
  return (
    <div className="banner bad" role="alert">
      <strong>{problem.title}</strong>
      {problem.detail && <div>{problem.detail}</div>}
      {problem.requestId && (
        <div className="hint">
          Request id: <span className="mono">{problem.requestId}</span>
        </div>
      )}
    </div>
  );
}

export function LoginPage({ insecure }: { insecure: boolean }) {
  const api = useApi();
  const { setSession, sessionEnded } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  // Back to the page the visitor was sent here from; only paths on this site.
  const from = (location.state as { from?: unknown } | null)?.from;
  const target = typeof from === "string" && from.startsWith("/") && !from.startsWith("//") ? from : "/";
  const [step, setStep] = useState<Step>("credentials");
  const [mode, setMode] = useState<CodeMode>("app");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState<TotpSetup | null>(null);
  // Two-factor is optional for this account, so setup can be skipped (the server checks again).
  const [canSkip, setCanSkip] = useState(false);
  const [warnInsecure, setWarnInsecure] = useState(insecure);
  const [problem, setProblem] = useState<Problem | null>(null);
  // While the server refuses tries, the submit button waits; the alert says until when.
  const [lockSeconds, setLockSeconds] = useState<number | null>(null);
  const locked = lockSeconds !== null;
  // A sign-in finished with a recovery code: held here so the page can say how many are left.
  const [recovered, setRecovered] = useState<SessionResponse | null>(null);

  useEffect(() => {
    if (lockSeconds === null) return;
    const timer = window.setTimeout(() => setLockSeconds(null), lockSeconds * 1000);
    return () => window.clearTimeout(timer);
  }, [lockSeconds]);

  const fail = (e: unknown) => {
    const p = signInProblem(e, step, mode);
    setProblem(p);
    setCode("");
    setLockSeconds(p.lockedFor ?? null);
    if (p.expired) {
      setStep("credentials");
      setMode("app");
      setSetup(null);
    }
  };
  const done = (res: SessionResponse, to: string = target) => {
    setSession(res);
    navigate(to, { replace: true });
  };

  const login = useMutation({
    mutationFn: () => api.login(email.trim(), password),
    onMutate: () => setProblem(null),
    onSuccess: async (res) => {
      setPassword("");
      if (res.insecure_transport) setWarnInsecure(true);
      if (res.status === "totp_setup_required" || res.status === "totp_setup_offered") {
        setCanSkip(res.status === "totp_setup_offered");
        setSetup(await api.totpSetup());
        setStep("setup");
      } else setStep("totp");
    },
    onError: fail,
  });
  const verify = useMutation({
    mutationFn: () => api.verifyTotp(mode === "recovery" ? RecoveryCode.normal(code) : code.trim()),
    onMutate: () => setProblem(null),
    onSuccess: (res) => {
      if (mode === "recovery") {
        setCode("");
        setRecovered(res);
        setStep("recovered");
      } else done(res);
    },
    onError: fail,
  });
  const skip = useMutation({
    mutationFn: () => api.skipTotp(),
    onMutate: () => setProblem(null),
    onSuccess: done,
    onError: (e) => {
      // Required since the password step: setting up is the only way on.
      if (e instanceof ApiError && e.code === "totp_required") {
        setCanSkip(false);
        setProblem({ title: e.message });
      } else fail(e);
    },
  });

  const emailOk = /^\S+@\S+$/.test(email.trim()) && email.length <= 254;
  const codeOk = mode === "recovery" ? RecoveryCode.valid(code) : /^\d{6}$/.test(code.trim());

  function submit(e: FormEvent) {
    e.preventDefault();
    if (locked) return;
    if (step === "credentials") {
      if (emailOk && password) login.mutate();
    } else if (step !== "recovered" && codeOk) verify.mutate();
  }

  function switchMode(next: CodeMode) {
    setMode(next);
    setCode("");
    setProblem(null);
  }

  const left = recovered?.recovery_codes_left ?? 0;
  const heading =
    step === "credentials"
      ? "Sign in to the console"
      : step === "setup"
        ? "Set up two-factor sign-in"
        : step === "recovered"
          ? "You are signed in"
          : mode === "recovery"
            ? "Use a recovery code"
            : "Enter your two-factor code";
  const lead =
    step === "credentials"
      ? "Use your admin email and password."
      : step === "recovered"
        ? left === 0
          ? "You used your last recovery code. Make a new set now, so you can still sign in if you lose your phone."
          : `You used a recovery code. You have ${left} recovery ${left === 1 ? "code" : "codes"} left, and each works once.`
      : step === "setup"
        ? canSkip
          ? "Recommended: scan the code with an authenticator app, then enter the 6-digit code it shows. You can also skip this for now and set it up later under Your account."
          : "Two-factor sign-in is required for your account. Scan the code with an authenticator app, then enter the 6-digit code it shows."
        : mode === "recovery"
          ? "Enter one of the recovery codes you saved. Each code works once."
          : "Enter the 6-digit code from your authenticator app.";
  const host = typeof window === "undefined" ? "" : window.location.host;

  return (
    <div className="login-page">
      <div className="login">
        <div className="login-brand">
          <BrandLockup size={44} tagline="Answers only from your own sources" />
        </div>
        <OfflineBanner />
        {warnInsecure && <InsecureBanner />}
        {sessionEnded && step === "credentials" && (
          <Banner tone="info">
            <strong>Your session ended.</strong> It timed out or was signed out from another device. Sign in again to carry on where you were.
          </Banner>
        )}
        <section className="login-panel" aria-labelledby="login-heading">
          <h1 id="login-heading">{heading}</h1>
          {host && (
            <p className="login-host">
              <span className="sr-only">Console address: </span>
              {host}
            </p>
          )}
          <p className="sub">{lead}</p>
          <form className="stack" onSubmit={submit} noValidate>
            {step === "credentials" && (
              <>
                <TextField label="Email" type="email" autoComplete="username" value={email} onChange={setEmail} maxLength={254} required />
                <TextField label="Password" type="password" autoComplete="current-password" value={password} onChange={setPassword} maxLength={256} required />
                <ProblemNote problem={problem} />
                <button className="primary" type="submit" disabled={!emailOk || !password || login.isPending || locked}>
                  {login.isPending ? "Signing in…" : "Continue"}
                </button>
              </>
            )}
            {step === "setup" && setup && (
              <>
                <QrCode text={setup.otpauth_uri} />
                <div className="hint">Cannot scan? Enter this key by hand:</div>
                <code className="secret">{setup.secret}</code>
              </>
            )}
            {step === "recovered" && recovered && (
              <>
                {left <= 2 ? (
                  <>
                    <button type="button" className="primary" onClick={() => done(recovered, "/security")}>
                      Make new recovery codes
                    </button>
                    <button type="button" className="ghost" onClick={() => done(recovered)}>
                      Continue to the console
                    </button>
                  </>
                ) : (
                  <>
                    <button type="button" className="primary" onClick={() => done(recovered)}>
                      Continue to the console
                    </button>
                    <button type="button" className="ghost" onClick={() => done(recovered, "/security")}>
                      Make new recovery codes
                    </button>
                  </>
                )}
                <p className="hint">
                  Making new codes needs a code from your authenticator app{left > 0 && ", and replaces the codes you have now"}. Lost your phone? Someone who manages
                  users can reset two-factor for your account.
                </p>
              </>
            )}
            {(step === "totp" || step === "setup") && (
              <>
                {mode === "recovery" ? (
                  <TextField
                    key="recovery"
                    label="Recovery code"
                    autoComplete="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    maxLength={9}
                    placeholder="k7m2-9xqp"
                    value={code}
                    onChange={(v) => setCode(RecoveryCode.clean(v))}
                    hint="Two groups of four letters or digits, as on your saved list."
                    error={code.length >= 8 && !codeOk ? "Use the format k7m2-9xqp." : undefined}
                    autoFocus
                  />
                ) : (
                  <TextField
                    key="app"
                    label="6-digit code"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    pattern="\d{6}"
                    maxLength={6}
                    value={code}
                    onChange={(v) => setCode(v.replace(/\D/g, ""))}
                    error={code && !codeOk ? "Enter exactly 6 digits." : undefined}
                    autoFocus
                  />
                )}
                <ProblemNote problem={problem} />
                <button className="primary" type="submit" disabled={!codeOk || verify.isPending || locked}>
                  {verify.isPending ? "Checking…" : "Verify"}
                </button>
                {step === "totp" && (
                  <button type="button" className="link login-switch" onClick={() => switchMode(mode === "app" ? "recovery" : "app")}>
                    {mode === "app" ? "Use a recovery code instead" : "Use a code from your app instead"}
                  </button>
                )}
              </>
            )}
            {step === "setup" && canSkip && (
              <button type="button" className="ghost" disabled={skip.isPending} onClick={() => skip.mutate()}>
                {skip.isPending ? "Signing in…" : "Skip for now"}
              </button>
            )}
          </form>
        </section>
        {step === "totp" && mode === "recovery" && (
          <p className="login-foot hint">No codes left and no phone? Someone who manages users can reset two-factor for your account.</p>
        )}
      </div>
    </div>
  );
}
