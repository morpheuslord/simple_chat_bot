import { useMutation } from "@tanstack/react-query";
import qrcode from "qrcode-generator";
import { useMemo, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import type { TotpSetup } from "../api/types";
import { ApiError } from "../api/client";
import { useApi, useAuth } from "../app/context";
import { BrandMark, ErrorNote, InsecureBanner, TextField } from "../components/ui";

type Step = "credentials" | "totp" | "setup";

/** Draws the otpauth link as an inline SVG QR code. */
export function QrCode({ text }: { text: string }) {
  const svg = useMemo(() => {
    const qr = qrcode(0, "M");
    qr.addData(text);
    qr.make();
    return qr.createDataURL(4, 8);
  }, [text]);
  return <img className="qr" src={svg} alt="TOTP QR code" width={180} height={180} />;
}

export function LoginPage({ insecure }: { insecure: boolean }) {
  const api = useApi();
  const { setSession } = useAuth();
  const navigate = useNavigate();
  const [step, setStep] = useState<Step>("credentials");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState<TotpSetup | null>(null);
  // Two-factor is optional for this account, so setup can be skipped (the server checks again).
  const [canSkip, setCanSkip] = useState(false);
  const [warnInsecure, setWarnInsecure] = useState(insecure);

  const login = useMutation({
    mutationFn: () => api.login(email.trim(), password),
    onSuccess: async (res) => {
      setPassword("");
      if (res.insecure_transport) setWarnInsecure(true);
      if (res.status === "totp_setup_required" || res.status === "totp_setup_offered") {
        setCanSkip(res.status === "totp_setup_offered");
        setSetup(await api.totpSetup());
        setStep("setup");
      } else setStep("totp");
    },
  });
  const verify = useMutation({
    mutationFn: () => api.verifyTotp(code.trim()),
    onSuccess: (res) => {
      setSession(res);
      navigate("/", { replace: true });
    },
    onError: () => setCode(""),
  });
  const skip = useMutation({
    mutationFn: () => api.skipTotp(),
    onSuccess: (res) => {
      setSession(res);
      navigate("/", { replace: true });
    },
    // Required since the password step: setting up is the only way on.
    onError: (e) => {
      if (e instanceof ApiError && e.code === "totp_required") setCanSkip(false);
    },
  });

  const emailOk = /^\S+@\S+$/.test(email.trim()) && email.length <= 254;
  const codeOk = /^\d{6}$/.test(code.trim());

  function submit(e: FormEvent) {
    e.preventDefault();
    if (step === "credentials") {
      if (emailOk && password) login.mutate();
    } else if (codeOk) verify.mutate();
  }

  const heading = step === "credentials" ? "Sign in" : step === "setup" ? "Set up two-factor sign-in" : "Two-factor code";
  const lead =
    step === "credentials"
      ? "Use your admin email and password."
      : step === "setup"
        ? canSkip
          ? "Recommended: scan the code with an authenticator app, then enter the 6-digit code it shows. You can also skip this for now and set it up later under Your account."
          : "Two-factor sign-in is required for your account. Scan the code with an authenticator app, then enter the 6-digit code it shows."
        : "Enter the 6-digit code from your authenticator app.";

  return (
    <div className="login-page">
      <div className="login">
        <div className="login-brand">
          <BrandMark size={30} />
          <span>
            <span className="brand-name">Simple Chat Bot</span>
            <span className="brand-sub">Operations console</span>
          </span>
        </div>
        {warnInsecure && <InsecureBanner />}
        <section className="login-panel" aria-labelledby="login-heading">
          <h1 id="login-heading">{heading}</h1>
          <p className="sub">{lead}</p>
          <form className="stack" onSubmit={submit}>
            {step === "credentials" && (
              <>
                <TextField label="Email" type="email" autoComplete="username" value={email} onChange={setEmail} maxLength={254} required />
                <TextField label="Password" type="password" autoComplete="current-password" value={password} onChange={setPassword} maxLength={256} required />
                <ErrorNote error={login.error} />
                <button className="primary" type="submit" disabled={!emailOk || !password || login.isPending}>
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
            {step !== "credentials" && (
              <>
                <TextField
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
                <ErrorNote error={verify.error} />
                <button className="primary" type="submit" disabled={!codeOk || verify.isPending}>
                  {verify.isPending ? "Checking…" : "Verify"}
                </button>
              </>
            )}
            {step === "setup" && (
              <>
                {canSkip && (
                  <button type="button" className="ghost" disabled={skip.isPending} onClick={() => skip.mutate()}>
                    {skip.isPending ? "Signing in…" : "Skip for now"}
                  </button>
                )}
                <ErrorNote error={skip.error} />
              </>
            )}
          </form>
        </section>
      </div>
    </div>
  );
}
