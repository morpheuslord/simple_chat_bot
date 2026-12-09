import { useMutation } from "@tanstack/react-query";
import qrcode from "qrcode-generator";
import { useMemo, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import type { TotpSetup } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { Card, ErrorNote, InsecureBanner, TextField } from "../components/ui";

type Step = "credentials" | "totp" | "setup";

/** Draws the otpauth link as an inline SVG QR code. */
export function QrCode({ text }: { text: string }) {
  const svg = useMemo(() => {
    const qr = qrcode(0, "M");
    qr.addData(text);
    qr.make();
    return qr.createDataURL(4, 8);
  }, [text]);
  return <img src={svg} alt="TOTP QR code" width={180} height={180} />;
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
  const [warnInsecure, setWarnInsecure] = useState(insecure);

  const login = useMutation({
    mutationFn: () => api.login(email.trim(), password),
    onSuccess: async (res) => {
      setPassword("");
      if (res.insecure_transport) setWarnInsecure(true);
      if (res.status === "totp_setup_required") {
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

  const emailOk = /^\S+@\S+$/.test(email.trim()) && email.length <= 254;
  const codeOk = /^\d{6}$/.test(code.trim());

  function submit(e: FormEvent) {
    e.preventDefault();
    if (step === "credentials") {
      if (emailOk && password) login.mutate();
    } else if (codeOk) verify.mutate();
  }

  return (
    <div className="login">
      {warnInsecure && <InsecureBanner />}
      <Card title="Sign in">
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
              <p>Set up two-factor sign-in. Scan this code with an authenticator app, then enter the 6-digit code it shows.</p>
              <QrCode text={setup.otpauth_uri} />
              <div className="hint">Cannot scan? Enter this key by hand:</div>
              <code>{setup.secret}</code>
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
        </form>
      </Card>
    </div>
  );
}
