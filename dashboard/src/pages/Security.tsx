import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../api/client";
import type { AdminSession, ConnectorState, IpIntelSettings, IpIntelSettingsUpdate, RemoteAccess, RemoteAccessCheck, RemoteAccessUpdate, RemoteCheckState } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { ReadOnlyNote } from "../components/access";
import { Reputation } from "../components/IpReputation";
import { Badge, Banner, ConfirmButton, CopyButton, Empty, ErrorNote, FormSection, Loading, Modal, PageHead, TextField } from "../components/ui";
import { Format } from "../lib/format";

/*
 * Access and security: how the console is reached from outside (owners change it, settings
 * viewers see it), the AbuseIPDB key for looking up visitors' addresses, where you are signed
 * in, and your two-factor recovery codes. Open to every signed-in user; each section shows
 * only what that user's access allows.
 */
export function SecurityPage() {
  const { can } = useAuth();
  return (
    <>
      <PageHead title="Access and security" subtitle="How this console is reached, where you are signed in, and how you sign in." />
      <div className="sections">
        {can("settings", "view") && <RemoteAccessSection />}
        {can("settings", "view") && <IpIntelSection />}
        <DevicesSection />
        <TwoFactorSection />
      </div>
    </>
  );
}

/** A failed read, with what to do about it and a way to try again. */
function ReadFailed({ error, what, onRetry }: { error: unknown; what: string; onRetry: () => void }) {
  const missing = error instanceof ApiError && error.status === 404;
  return (
    <div className="stack">
      {missing ? (
        <Banner tone="warn">
          <strong>This server cannot show {what} yet.</strong> The admin API is older than this console. Update the API service to the same release, then reload.
        </Banner>
      ) : (
        <ErrorNote error={error} />
      )}
      <div className="row">
        <button type="button" className="small" onClick={onRetry}>
          Try again
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// Remote access through Cloudflare

export interface RemoteDraft {
  domain: string;
  token: string;
  /** Typing a new token over a stored one. */
  replacing: boolean;
  team: string;
  aud: string;
}

const HOSTNAME = /^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$/i;

/** Remote access form logic, kept out of the component so it can be tested on its own. */
export class RemoteForm {
  static fromRemote(ra: RemoteAccess): RemoteDraft {
    return { domain: ra.console_domain ?? "", token: "", replacing: false, team: ra.access_team_domain ?? "", aud: ra.access_aud ?? "" };
  }

  /** True when the form asks for a token: none is stored, or the person chose Replace. Never when the environment sets it. */
  static wantsToken(d: RemoteDraft, ra: RemoteAccess): boolean {
    if (ra.token_from_environment) return false;
    return !ra.token_set || d.replacing;
  }

  static hostProblem(text: string): string | null {
    const value = text.trim();
    if (/^[a-z]+:\/\//i.test(value) || value.includes("/")) return "Enter just the hostname, such as console.example.com, without https:// or a path.";
    if (!HOSTNAME.test(value)) return "Enter a hostname such as console.example.com.";
    return null;
  }

  static validate(d: RemoteDraft, ra: RemoteAccess): Partial<Record<keyof RemoteDraft, string>> {
    const e: Partial<Record<keyof RemoteDraft, string>> = {};
    const domain = d.domain.trim().toLowerCase();
    // A domain set by CONSOLE_DOMAIN is checked by the server, not here.
    if (!ra.console_domain_from_environment) {
      if (!domain) e.domain = "Enter the console's domain, such as console.example.com.";
      else {
        const problem = RemoteForm.hostProblem(domain);
        if (problem) e.domain = problem;
        else if (domain === ra.chat_domain.trim().toLowerCase()) e.domain = `Use a different domain from the chat (${ra.chat_domain}). The chat keeps its own tunnel.`;
      }
    }
    if (RemoteForm.wantsToken(d, ra)) {
      const token = d.token.trim();
      if (!token) e.token = "Paste the tunnel token from Cloudflare.";
      else if (!/^[A-Za-z0-9+/=_.-]{40,4096}$/.test(token)) e.token = "That does not look like a tunnel token. Copy the long text after --token in the tunnel's install command.";
    }
    if (!ra.access_from_environment) {
      const team = d.team.trim();
      const aud = d.aud.trim();
      if (team && !aud) e.aud = "Fill in both Access fields, or leave both empty.";
      else if (aud && !team) e.team = "Fill in both Access fields, or leave both empty.";
      if (team && !e.team) {
        const problem = RemoteForm.hostProblem(team);
        if (problem) e.team = "Enter your Access team domain, such as yourteam.cloudflareaccess.com.";
      }
      if (aud && !e.aud && !/^[A-Za-z0-9]{16,128}$/.test(aud)) e.aud = "Paste the Application Audience (AUD) tag: one long run of letters and digits.";
    }
    return e;
  }

  /** The PUT body that turns remote access on with these values. A stored token is kept unless replaced. */
  static toUpdate(d: RemoteDraft, ra: RemoteAccess): RemoteAccessUpdate {
    return {
      enabled: true,
      console_domain: ra.console_domain_from_environment ? ra.console_domain : d.domain.trim().toLowerCase(),
      tunnel_token: RemoteForm.wantsToken(d, ra) ? d.token.trim() : null,
      access_team_domain: ra.access_from_environment ? ra.access_team_domain : d.team.trim().toLowerCase() || null,
      access_aud: ra.access_from_environment ? ra.access_aud : d.aud.trim() || null,
    };
  }

  /** Turning it off keeps every stored value, so turning it on again is one click. */
  static toDisable(ra: RemoteAccess): RemoteAccessUpdate {
    return { enabled: false, console_domain: ra.console_domain, tunnel_token: null, access_team_domain: ra.access_team_domain, access_aud: ra.access_aud };
  }
}

const CONNECTOR_TEXT: Record<ConnectorState, string> = {
  not_deployed: "The console-tunnel container does not report here. Check its logs (docker compose logs console-tunnel); the console domain check tests the whole path.",
  stopped: "Stopped. It starts when remote access is turned on.",
  starting: "Starting and connecting to Cloudflare.",
  connected: "Connected to Cloudflare.",
  error: "Cannot connect to Cloudflare.",
};
const CONNECTOR_TONE: Record<ConnectorState, "ok" | "warn" | "bad" | ""> = { not_deployed: "", stopped: "", starting: "warn", connected: "ok", error: "bad" };

export function connectorText(c: RemoteAccess["connector"]): string {
  const base = CONNECTOR_TEXT[c.state] ?? "Connector state unknown.";
  return c.state === "connected" && c.connections > 0 ? `${base.replace(/\.$/, "")} (${c.connections} ${c.connections === 1 ? "connection" : "connections"}).` : base;
}

const CHECK_LABEL: Record<RemoteCheckState, string> = { ok: "Working", warn: "Needs a look", fail: "Not working", unknown: "Not checked" };

/** The four checks the server runs, in the order they matter. Shown even before the first test. */
const CHECK_DEFAULTS: { id: RemoteAccessCheck["id"]; title: string; detail: string }[] = [
  { id: "connector", title: "Tunnel connector", detail: "Whether the console's own connector is running and connected to Cloudflare." },
  { id: "domain", title: "Console domain", detail: "Whether the console domain answers over HTTPS through the tunnel." },
  { id: "access", title: "Cloudflare Access", detail: "Whether Access asks for a sign-in before anyone reaches the console." },
  { id: "cookies", title: "Secure cookies", detail: "Whether sign-in cookies are sent only over HTTPS on the console domain." },
];

/** The server's checks in a fixed order; any the server did not send show as not checked. */
export function checkTiles(checks: RemoteAccessCheck[]): RemoteAccessCheck[] {
  const known = CHECK_DEFAULTS.map((d) => {
    const found = checks.find((c) => c.id === d.id);
    const state: RemoteCheckState = found && found.state in CHECK_LABEL ? found.state : "unknown";
    return { id: d.id, state, title: found?.title || d.title, detail: found?.detail || d.detail };
  });
  const extra = checks.filter((c) => !CHECK_DEFAULTS.some((d) => d.id === c.id)).map((c) => ({ ...c, state: c.state in CHECK_LABEL ? c.state : ("unknown" as const) }));
  return [...known, ...extra];
}

function CheckTiles({ ra }: { ra: RemoteAccess }) {
  return (
    <ul className="check-tiles" aria-label="Remote access checks">
      {checkTiles(ra.checks).map((c) => (
        <li key={c.id} className="check-tile" data-state={c.state} aria-label={`${c.title}: ${CHECK_LABEL[c.state]}`}>
          <div className="check-state">
            <span className="check-dot" aria-hidden="true" />
            {CHECK_LABEL[c.state]}
          </div>
          <div className="check-title">{c.title}</div>
          <p className="check-detail">{c.detail}</p>
        </li>
      ))}
    </ul>
  );
}

function RemoteAccessSection() {
  const api = useApi();
  const q = useQuery({ queryKey: ["remote-access"], queryFn: () => api.remoteAccess() });
  return (
    <FormSection
      title="Reach the console through Cloudflare"
      description="Give the console its own domain through its own Cloudflare Tunnel. The chat keeps its own tunnel and domain, and the console still works on its published port on your network."
    >
      {q.isPending ? (
        <Loading label="Reading remote access" />
      ) : q.data ? (
        <RemoteAccessEditor ra={q.data} />
      ) : (
        <ReadFailed error={q.error} what="remote access settings" onRetry={() => void q.refetch()} />
      )}
    </FormSection>
  );
}

function RemoteAccessEditor({ ra }: { ra: RemoteAccess }) {
  const api = useApi();
  const qc = useQueryClient();
  const { access } = useAuth();
  const owner = access.role === "owner";
  const [d, setD] = useState<RemoteDraft>(() => RemoteForm.fromRemote(ra));
  const [errors, setErrors] = useState<Partial<Record<keyof RemoteDraft, string>>>({});
  const [invalid, setInvalid] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [confirmOff, setConfirmOff] = useState(false);
  const edit = (patch: Partial<RemoteDraft>) => {
    setMessage(null);
    setD((x) => ({ ...x, ...patch }));
  };
  const store = (next: RemoteAccess) => {
    qc.setQueryData(["remote-access"], next);
    setD(RemoteForm.fromRemote(next));
    setErrors({});
    setInvalid(false);
  };

  const check = useMutation({ mutationFn: () => api.checkRemoteAccess(), onMutate: () => setMessage(null), onSuccess: (next) => qc.setQueryData(["remote-access"], next) });
  const save = useMutation({
    mutationFn: (body: RemoteAccessUpdate) => api.updateRemoteAccess(body),
    onMutate: () => setMessage(null),
    onSuccess: (next) => {
      store(next);
      setMessage("Remote access saved. The connector restarts with the new settings. Give it a minute, then run Test connection.");
    },
  });
  const off = useMutation({
    mutationFn: () => api.updateRemoteAccess(RemoteForm.toDisable(ra)),
    onSuccess: (next) => {
      setConfirmOff(false);
      store(next);
      setMessage("Remote access is off. The console still works on its published port on your network.");
    },
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    const found = RemoteForm.validate(d, ra);
    setErrors(found);
    const bad = Object.keys(found).length > 0;
    setInvalid(bad);
    if (!bad) save.mutate(RemoteForm.toUpdate(d, ra));
  }

  const tone = CONNECTOR_TONE[ra.connector.state] ?? "";
  // Both set in the environment: remote access is on by default until someone turns it off here.
  const envReady = ra.console_domain_from_environment && ra.token_from_environment;
  return (
    <div className="stack remote">
      <div className="remote-status">
        <div className="row">
          {ra.enabled ? <Badge tone="ok">On</Badge> : <Badge>Off</Badge>}
          <span>{ra.enabled && ra.console_domain ? <>The console answers on <span className="mono">{ra.console_domain}</span>.</> : "The console is only reachable on your network."}</span>
        </div>
        {ra.enabled_from_environment && <p className="hint">On because CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN are set in the server environment. If you turn it off here, it stays off, also after a restart.</p>}
        {envReady && !ra.enabled && <p className="hint">Turned off here, so it stays off even though CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN are set. Save remote access to turn it back on.</p>}
        <p className="connector-line" data-tone={tone || undefined}>
          <span className="check-dot" aria-hidden="true" />
          <span>
            <span className="sr-only">Tunnel connector: </span>
            {connectorText(ra.connector)}
            {ra.connector.detail && <span className="muted"> {ra.connector.detail}</span>}
          </span>
        </p>
      </div>

      <CheckTiles ra={ra} />
      <div className="row between">
        <span className="hint">{ra.checked_at ? <>Checked <time dateTime={ra.checked_at} title={Format.dateTime(ra.checked_at)}>{Format.relative(ra.checked_at)}</time>.</> : "Not checked yet. Run Test connection to see whether the tunnel, domain and sign-in protection work."}</span>
        <button type="button" className="small" disabled={check.isPending} onClick={() => check.mutate()}>
          {check.isPending ? "Testing…" : "Test connection"}
        </button>
      </div>
      <ErrorNote error={check.error} />

      {!owner && (
        <Banner tone="info">
          <strong>View only.</strong> Only an owner can change remote access. You can still run Test connection.
        </Banner>
      )}
      {message && <Banner tone="ok">{message}</Banner>}
      {invalid && <Banner tone="bad">Fix the highlighted fields.</Banner>}
      <ErrorNote error={save.error} />

      <form className="stack" onSubmit={submit} noValidate>
        <fieldset className="editable stack" disabled={!owner}>
          <TextField
            label="Console domain"
            placeholder="console.example.com"
            autoComplete="off"
            spellCheck={false}
            value={d.domain}
            onChange={(domain) => edit({ domain })}
            readOnly={ra.console_domain_from_environment}
            error={errors.domain}
            hint={
              ra.console_domain_from_environment
                ? "Set by CONSOLE_DOMAIN in the server environment, so change it there."
                : `The hostname you routed to this console in Cloudflare. Not the chat domain (${ra.chat_domain}).`
            }
          />
          {ra.token_from_environment ? (
            <div className="field">
              <span className="lbl" id="tunnel-token-label">Tunnel token</span>
              <div className="row" role="group" aria-labelledby="tunnel-token-label">
                <Badge tone="ok">Saved</Badge>
                <span className="hint">Set by CONSOLE_TUNNEL_TOKEN in the server environment, so change it there.</span>
              </div>
            </div>
          ) : ra.token_set && !d.replacing ? (
            <div className="field">
              <span className="lbl" id="tunnel-token-label">Tunnel token</span>
              <div className="row" role="group" aria-labelledby="tunnel-token-label">
                <Badge tone="ok">Saved</Badge>
                <span className="hint">Stored encrypted on the server and never shown again.</span>
                <button type="button" className="small" onClick={() => edit({ replacing: true, token: "" })}>
                  Replace
                </button>
              </div>
            </div>
          ) : (
            <div className="row form-row">
              <TextField
                label="Tunnel token"
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={d.token}
                onChange={(token) => edit({ token })}
                error={errors.token}
                hint="From the console tunnel's install command in Cloudflare: the long text after --token."
              />
              {d.replacing && (
                <button type="button" className="small" onClick={() => edit({ replacing: false, token: "" })}>
                  Keep saved token
                </button>
              )}
            </div>
          )}
          <div className="grid cols-2">
            <TextField
              label="Access team domain"
              placeholder="yourteam.cloudflareaccess.com"
              autoComplete="off"
              spellCheck={false}
              value={d.team}
              onChange={(team) => edit({ team })}
              readOnly={ra.access_from_environment}
              error={errors.team}
              hint={ra.access_from_environment ? undefined : "Optional. Cloudflare Access asks for a sign-in before anyone reaches the console."}
            />
            <TextField
              label="Access audience tag"
              autoComplete="off"
              spellCheck={false}
              value={d.aud}
              onChange={(aud) => edit({ aud })}
              readOnly={ra.access_from_environment}
              error={errors.aud}
              hint={ra.access_from_environment ? undefined : "The Application Audience (AUD) tag of the Access application for the console domain."}
            />
          </div>
          {ra.access_from_environment && <p className="hint">Both Access values come from the server's environment, so change them there.</p>}
        </fieldset>
        {owner && (
          <div className="row">
            <button type="submit" className="primary" disabled={save.isPending}>
              {save.isPending ? "Saving…" : "Save remote access"}
            </button>
            {ra.enabled && (
              <button type="button" className="danger" onClick={() => setConfirmOff(true)}>
                Turn off remote access
              </button>
            )}
            {!ra.enabled && <span className="hint">Saving turns remote access on.</span>}
          </div>
        )}
      </form>

      {confirmOff && (
        <Modal
          title="Turn off remote access?"
          onClose={() => setConfirmOff(false)}
          footer={
            <>
              <button type="button" onClick={() => setConfirmOff(false)}>
                Cancel
              </button>
              <button type="button" className="danger" disabled={off.isPending} onClick={() => off.mutate()}>
                {off.isPending ? "Turning off…" : "Turn off remote access"}
              </button>
            </>
          }
        >
          <div className="stack">
            <p>
              The tunnel connector stops and the console no longer answers on {ra.console_domain ? <span className="mono">{ra.console_domain}</span> : "its domain"}. Anyone signed in
              through it is cut off.
            </p>
            <p className="muted">The console keeps working on its published port on your network, and the chat is not affected. Your settings are kept for next time.</p>
            {envReady && <p className="muted">It stays off after a restart, even though CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN are set in the server environment.</p>}
            <ErrorNote error={off.error} />
          </div>
        </Modal>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// AbuseIPDB key for IP reputation

export interface IpIntelDraft {
  key: string;
  /** Typing a new key over a saved one. */
  replacing: boolean;
  maxAge: string;
}

/** AbuseIPDB form logic, kept out of the component so it can be tested on its own. The key is never read back, only replaced or cleared. */
export class IpIntelForm {
  static fromSettings(s: IpIntelSettings): IpIntelDraft {
    return { key: "", replacing: false, maxAge: String(s.max_age_days) };
  }

  /** True when the form asks for a key: none is saved here, or the person chose Replace. Never when the environment sets it. */
  static wantsKey(d: IpIntelDraft, s: IpIntelSettings): boolean {
    if (s.source === "env") return false;
    return !(s.configured && s.source === "dashboard") || d.replacing;
  }

  static validate(d: IpIntelDraft, s: IpIntelSettings): Partial<Record<keyof IpIntelDraft, string>> {
    const e: Partial<Record<keyof IpIntelDraft, string>> = {};
    const days = d.maxAge.trim();
    if (!/^\d{1,3}$/.test(days) || Number(days) < 1 || Number(days) > 365) e.maxAge = "Enter whole days from 1 to 365.";
    if (IpIntelForm.wantsKey(d, s)) {
      const key = d.key.trim();
      if (!key && d.replacing) e.key = "Paste the new key, or keep the saved one.";
      else if (key && !/^[A-Za-z0-9_-]{20,200}$/.test(key)) e.key = "That does not look like an AbuseIPDB key. Copy it from the API page of your AbuseIPDB account.";
    }
    return e;
  }

  /** The PUT body. The key is only sent when one was typed; leaving it out keeps the saved key. */
  static toUpdate(d: IpIntelDraft, s: IpIntelSettings): IpIntelSettingsUpdate {
    const key = d.key.trim();
    return { max_age_days: Number(d.maxAge.trim()), ...(IpIntelForm.wantsKey(d, s) && key ? { api_key: key } : {}) };
  }
}

const ABUSEIPDB_KEYS = "https://www.abuseipdb.com/account/api";

function IpIntelSection() {
  const api = useApi();
  const q = useQuery({ queryKey: Reputation.SETTINGS, queryFn: () => api.ipIntelSettings() });
  return (
    <FormSection
      id="abuseipdb"
      title="AbuseIPDB"
      description={
        <>
          Look up visitors' addresses in the request log and on the Bans page: how often they were reported for abuse, who runs the network, and whether they
          are a Tor exit. A free key from the{" "}
          <a href={ABUSEIPDB_KEYS} target="_blank" rel="noopener noreferrer">
            API page of your AbuseIPDB account
          </a>{" "}
          is enough; answers are kept for a day so the daily limit goes a long way.
        </>
      }
    >
      {q.isPending ? (
        <Loading label="Reading AbuseIPDB settings" />
      ) : q.data ? (
        <IpIntelEditor settings={q.data} />
      ) : (
        <ReadFailed error={q.error} what="AbuseIPDB settings" onRetry={() => void q.refetch()} />
      )}
    </FormSection>
  );
}

function IpIntelEditor({ settings: s }: { settings: IpIntelSettings }) {
  const api = useApi();
  const qc = useQueryClient();
  const editable = useAuth().can("settings", "edit");
  const [d, setD] = useState<IpIntelDraft>(() => IpIntelForm.fromSettings(s));
  const [errors, setErrors] = useState<Partial<Record<keyof IpIntelDraft, string>>>({});
  const [message, setMessage] = useState<string | null>(null);
  const edit = (patch: Partial<IpIntelDraft>) => {
    setMessage(null);
    setD((x) => ({ ...x, ...patch }));
  };
  /** Keeps the new answer, forgets the typed key, and lets open reputation panels ask again with the new settings. */
  const store = (next: IpIntelSettings, text: string) => {
    qc.setQueryData(Reputation.SETTINGS, next);
    void qc.invalidateQueries({ queryKey: Reputation.LOOKUPS });
    setD(IpIntelForm.fromSettings(next));
    setErrors({});
    setMessage(text);
  };
  const save = useMutation({
    mutationFn: (body: IpIntelSettingsUpdate) => api.updateIpIntelSettings(body),
    onMutate: () => setMessage(null),
    onSuccess: (next) => store(next, "AbuseIPDB settings saved."),
  });
  const clear = useMutation({
    mutationFn: () => api.updateIpIntelSettings({ api_key: null }),
    onMutate: () => setMessage(null),
    onSuccess: (next) => store(next, "The AbuseIPDB key is removed. Addresses are not looked up until you add a key again."),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    const found = IpIntelForm.validate(d, s);
    setErrors(found);
    if (Object.keys(found).length === 0) save.mutate(IpIntelForm.toUpdate(d, s));
  }

  const fromEnv = s.source === "env";
  const hint = s.key_hint ? <> (key ending <span className="mono">{s.key_hint}</span>)</> : null;
  return (
    <div className="stack">
      <div className="row">
        {s.configured ? <Badge tone="ok">On</Badge> : <Badge>Off</Badge>}
        <span>
          {!s.configured
            ? "No key is set, so addresses are not looked up."
            : fromEnv
              ? <>Using the key from the server environment{hint}.</>
              : <>Using the key saved here{hint}.</>}
        </span>
      </div>

      {!editable && <ReadOnlyNote area="settings" />}
      {message && <Banner tone="ok">{message}</Banner>}
      {Object.keys(errors).length > 0 && <Banner tone="bad">Fix the highlighted fields.</Banner>}
      <ErrorNote error={save.error || clear.error} />

      <form className="stack" onSubmit={submit} noValidate>
        <fieldset className="editable stack" disabled={!editable}>
          {fromEnv ? (
            <div className="field">
              <span className="lbl" id="abuseipdb-key-label">API key</span>
              <div className="row" role="group" aria-labelledby="abuseipdb-key-label">
                <Badge tone="ok">Saved</Badge>
                <span className="hint">Set by ABUSEIPDB_API_KEY in the server environment, so change it there. A key saved in the dashboard is not used while that is set.</span>
              </div>
            </div>
          ) : !IpIntelForm.wantsKey(d, s) ? (
            <div className="field">
              <span className="lbl" id="abuseipdb-key-label">API key</span>
              <div className="row" role="group" aria-labelledby="abuseipdb-key-label">
                <Badge tone="ok">Saved</Badge>
                <span className="hint">Never shown again; only its last characters are.</span>
                <button type="button" className="small" onClick={() => edit({ replacing: true, key: "" })}>
                  Replace key
                </button>
                {editable && (
                  <ConfirmButton label="Clear key" confirmLabel="Confirm clear" disabled={clear.isPending} onConfirm={() => clear.mutate()} />
                )}
              </div>
            </div>
          ) : (
            <div className="row form-row">
              <TextField
                label="API key"
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={d.key}
                onChange={(key) => edit({ key })}
                error={errors.key}
                hint={s.configured ? "The new key replaces the saved one when you save." : "Leave empty to keep lookups off."}
              />
              {d.replacing && (
                <button type="button" className="small" onClick={() => edit({ replacing: false, key: "" })}>
                  Keep saved key
                </button>
              )}
            </div>
          )}
          <TextField
            label="Report age (days)"
            inputMode="numeric"
            value={d.maxAge}
            onChange={(maxAge) => edit({ maxAge })}
            error={errors.maxAge}
            hint="Only reports from this many recent days count toward the score. 1 to 365."
          />
        </fieldset>
        {editable && (
          <div className="row">
            <button type="submit" className="primary" disabled={save.isPending}>
              {save.isPending ? "Saving…" : "Save AbuseIPDB settings"}
            </button>
          </div>
        )}
      </form>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// Signed-in devices

const ROUTE_LABEL: Record<AdminSession["route"], string> = { console: "Console domain", local: "Local network" };

function sortSessions(items: AdminSession[]): AdminSession[] {
  return [...items].sort((a, b) => Number(b.current) - Number(a.current) || b.last_seen_at.localeCompare(a.last_seen_at));
}

function DevicesSection() {
  const api = useApi();
  const qc = useQueryClient();
  const { forget } = useAuth();
  const q = useQuery({ queryKey: ["auth-sessions"], queryFn: () => api.sessions() });
  const [confirmCurrent, setConfirmCurrent] = useState<AdminSession | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const revoke = useMutation({
    mutationFn: (s: AdminSession) => api.revokeSession(s.id),
    onMutate: () => setMessage(null),
    onSuccess: (_r, s) => {
      if (s.current) {
        setConfirmCurrent(null);
        forget();
        return;
      }
      setMessage(`Signed out ${s.device || "that device"}.`);
      void qc.invalidateQueries({ queryKey: ["auth-sessions"] });
    },
    // A device that already signed out or expired: show the list as it is now.
    onError: () => void qc.invalidateQueries({ queryKey: ["auth-sessions"] }),
  });
  const others = useMutation({
    mutationFn: () => api.revokeOtherSessions(),
    onMutate: () => setMessage(null),
    onSuccess: (r) => {
      const n = r?.revoked ?? 0;
      setMessage(n === 0 ? "No other devices were signed in." : `Signed out ${n} other ${n === 1 ? "device" : "devices"}.`);
      void qc.invalidateQueries({ queryKey: ["auth-sessions"] });
    },
  });

  const items = q.data ? sortSessions(q.data.items) : [];
  const otherCount = items.filter((s) => !s.current).length;
  return (
    <FormSection
      title="Signed-in devices"
      description={
        q.data ? (
          <>
            You are signed out after {Format.duration(q.data.idle_timeout_s)} without activity, and {Format.duration(q.data.absolute_timeout_s)} after signing in even if you keep
            working.
          </>
        ) : (
          "Browsers where your account is signed in right now."
        )
      }
      actions={
        q.data && (
          <button type="button" className="small" disabled={otherCount === 0 || others.isPending} onClick={() => others.mutate()}>
            {others.isPending ? "Signing out…" : "Sign out everywhere else"}
          </button>
        )
      }
    >
      {q.isPending ? (
        <Loading label="Reading your devices" />
      ) : !q.data ? (
        <ReadFailed error={q.error} what="your signed-in devices" onRetry={() => void q.refetch()} />
      ) : items.length === 0 ? (
        <Empty>No signed-in devices were listed, not even this one. Reload the page; if this stays empty, sign out and in again.</Empty>
      ) : (
        <>
          {message && <Banner tone="ok">{message}</Banner>}
          <ErrorNote error={revoke.error ?? others.error} />
          <div className="table-wrap stack-table-wrap">
            <table className="stack-table">
              <caption className="sr-only">Your signed-in devices</caption>
              <thead>
                <tr>
                  <th scope="col">Device</th>
                  <th scope="col">Where</th>
                  <th scope="col">Signed in</th>
                  <th scope="col">Last active</th>
                  <th scope="col">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.map((s) => (
                  <tr key={s.id} aria-current={s.current ? "true" : undefined}>
                    <td data-label="Device">
                      <div className="row device-cell">
                        <span className="device-name">{s.device || "Unknown browser"}</span>
                        {s.current && <Badge tone="info">This device</Badge>}
                      </div>
                    </td>
                    <td data-label="Where">
                      <div>{ROUTE_LABEL[s.route] ?? s.route}</div>
                      <div className="hint mono">{s.ip ?? "Address unknown"}</div>
                    </td>
                    <td data-label="Signed in">{Format.dateTime(s.created_at)}</td>
                    <td data-label="Last active">
                      <time dateTime={s.last_seen_at} title={Format.dateTime(s.last_seen_at)}>
                        {Format.relative(s.last_seen_at)}
                      </time>
                    </td>
                    <td className="cell-action">
                      <button
                        type="button"
                        className="small"
                        aria-label={`Sign out ${s.device || "this browser"}${s.current ? " (this device)" : ""}`}
                        disabled={revoke.isPending && revoke.variables?.id === s.id}
                        onClick={() => (s.current ? setConfirmCurrent(s) : revoke.mutate(s))}
                      >
                        Sign out
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {confirmCurrent && (
        <Modal
          title="Sign out of this device?"
          onClose={() => setConfirmCurrent(null)}
          footer={
            <>
              <button type="button" onClick={() => setConfirmCurrent(null)}>
                Stay signed in
              </button>
              <button type="button" className="danger" disabled={revoke.isPending} onClick={() => revoke.mutate(confirmCurrent)}>
                {revoke.isPending ? "Signing out…" : "Sign out"}
              </button>
            </>
          }
        >
          <div className="stack">
            <p>This is the browser you are using now. You go back to the sign-in page, and anything you have not saved is lost.</p>
            <ErrorNote error={revoke.error} />
          </div>
        </Modal>
      )}
    </FormSection>
  );
}

// ---------------------------------------------------------------------------------------------
// Two-factor and recovery codes

function downloadText(filename: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function TwoFactorSection() {
  const api = useApi();
  const { admin, recoveryCodesLeft, refresh } = useAuth();
  const [asking, setAsking] = useState(false);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  // Whether the new set replaced codes that were still usable, so the notice does not mention old codes that never existed.
  const [replacedOld, setReplacedOld] = useState(false);
  const codeOk = /^\d{6}$/.test(code);
  const make = useMutation({
    mutationFn: () => api.makeRecoveryCodes(code),
    onSuccess: (r) => {
      setReplacedOld(recoveryCodesLeft > 0);
      setCodes(r.codes);
      setAsking(false);
      setCode("");
      void refresh();
    },
    onError: (e) => {
      setCode("");
      // Sent with skipAuthRedirect: a wrong code is a 401 that keeps the session, any other 401 means it ended.
      if (e instanceof ApiError && e.status === 401 && e.code !== "invalid_code") void refresh();
    },
  });
  if (!admin) return null;
  const enrolled = admin.totp_enrolled;
  const left = recoveryCodesLeft;
  const fileText = () =>
    [
      "Simple Chat Bot console: two-factor recovery codes",
      `Account: ${admin.email}`,
      `Console: ${window.location.host}`,
      `Made: ${new Date().toISOString().slice(0, 10)}`,
      "Each code works once, in place of a code from your authenticator app.",
      "",
      ...(codes ?? []),
      "",
    ].join("\n");

  return (
    <FormSection
      title="Two-factor sign-in"
      description="A code from an authenticator app at every sign-in. Recovery codes let you in if you lose your phone."
    >
      <dl className="kv">
        <dt>Status</dt>
        <dd>{enrolled ? <Badge tone="ok">On</Badge> : <Badge tone="warn">Off</Badge>}</dd>
        {enrolled && (
          <>
            <dt>Recovery codes left</dt>
            <dd>{left}</dd>
          </>
        )}
      </dl>

      {!enrolled && (
        <p>
          Two-factor sign-in is off for your account. <Link to="/account">Set it up under Your account</Link>, then come back here to make recovery codes.
        </p>
      )}

      {enrolled && !codes && left === 0 && !asking && (
        <Banner tone="warn">
          <strong>You have no recovery codes.</strong> Make a set now so you can still sign in if you lose your phone.
        </Banner>
      )}

      {enrolled && !codes && !asking && (
        <div className="row">
          <button type="button" className={left === 0 ? "primary" : undefined} onClick={() => { setAsking(true); make.reset(); }}>
            Make new recovery codes
          </button>
        </div>
      )}

      {enrolled && asking && (
        <form className="stack" onSubmit={(e) => { e.preventDefault(); if (codeOk) make.mutate(); }}>
          <p className="hint">Enter the current code from your authenticator app to confirm it is you.{left > 0 && " Your old recovery codes stop working as soon as the new ones are made."}</p>
          <TextField
            label="6-digit code"
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={6}
            value={code}
            onChange={(v) => setCode(v.replace(/\D/g, ""))}
            error={code && !codeOk ? "Enter exactly 6 digits." : undefined}
            autoFocus
          />
          <ErrorNote error={make.error} />
          <div className="row">
            <button type="submit" className="primary" disabled={!codeOk || make.isPending}>
              {make.isPending ? "Making codes…" : "Make codes"}
            </button>
            <button type="button" onClick={() => { setAsking(false); setCode(""); }}>
              Cancel
            </button>
          </div>
        </form>
      )}

      {codes && (
        <div className="stack recovery">
          <Banner tone="warn">
            <strong>Save these codes now. They are shown only once.</strong> {replacedOld && "Your old recovery codes no longer work. "}Each new code works once.
          </Banner>
          <ol className="recovery-codes" aria-label="Your new recovery codes">
            {codes.map((c) => (
              <li key={c} className="mono">
                {c}
              </li>
            ))}
          </ol>
          <div className="row">
            <CopyButton text={codes.join("\n")} label="Copy codes" />
            <button type="button" className="small" onClick={() => downloadText("simple-chat-bot-recovery-codes.txt", fileText())}>
              Download .txt
            </button>
            <button type="button" className="small primary" onClick={() => setCodes(null)}>
              I have saved them
            </button>
          </div>
        </div>
      )}
    </FormSection>
  );
}
