import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { PROVIDER_KINDS, type Price, type Provider, type ProviderKind } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { ReadOnlyNote } from "../components/access";
import { Badge, Banner, Card, ConfirmButton, Empty, ErrorNote, Loading, Modal, PageHead, SelectField, Tabs, TextField, Toggle } from "../components/ui";
import { BotForm } from "../lib/botForm";
import { Format } from "../lib/format";

/** Credential keys each provider kind accepts, with which ones are required. */
export const CREDENTIAL_FIELDS: Record<ProviderKind, { key: string; required: boolean }[]> = {
  openai: [{ key: "api_key", required: true }],
  anthropic: [{ key: "api_key", required: true }],
  google: [{ key: "api_key", required: true }],
  groq: [{ key: "api_key", required: true }],
  mistral: [{ key: "api_key", required: true }],
  openrouter: [{ key: "api_key", required: true }],
  openai_compatible: [{ key: "api_key", required: false }],
  ollama: [{ key: "api_key", required: false }],
  bedrock: [
    { key: "access_key_id", required: true },
    { key: "secret_access_key", required: true },
    { key: "region", required: true },
    { key: "session_token", required: false },
  ],
};
const NEEDS_URL: ProviderKind[] = ["ollama", "openai_compatible"];
const SECRET_KEYS = new Set(["api_key", "secret_access_key", "session_token", "access_key_id"]);

export function ProvidersPage() {
  const [tab, setTab] = useState<"providers" | "prices">("providers");
  const { can } = useAuth();
  return (
    <>
      <PageHead title="Providers & pricing" subtitle="Credentials are write-only: once saved they are never shown again." />
      {!can("providers", "edit") && <ReadOnlyNote area="providers" />}
      <Tabs active={tab} onChange={setTab} tabs={[{ key: "providers", label: "Providers" }, { key: "prices", label: "Price table" }]} />
      {tab === "providers" ? <ProviderList /> : <PriceTable />}
    </>
  );
}

function CredentialInputs({ kind, values, onChange, requireAll }: { kind: ProviderKind; values: Record<string, string>; onChange: (v: Record<string, string>) => void; requireAll: boolean }) {
  return (
    <>
      {CREDENTIAL_FIELDS[kind].map((f) => (
        <TextField
          key={f.key}
          label={`${f.key}${f.required && requireAll ? " (required)" : ""}`}
          type={SECRET_KEYS.has(f.key) ? "password" : "text"}
          autoComplete="off"
          spellCheck={false}
          value={values[f.key] ?? ""}
          onChange={(v) => onChange({ ...values, [f.key]: v })}
          maxLength={4096}
        />
      ))}
    </>
  );
}

function ProviderList() {
  const api = useApi();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["providers"], queryFn: () => api.providers() });
  const refresh = () => qc.invalidateQueries({ queryKey: ["providers"] });
  const [creating, setCreating] = useState(false);
  const [replacing, setReplacing] = useState<Provider | null>(null);
  const [testResult, setTestResult] = useState<Record<string, string>>({});
  const toggle = useMutation({ mutationFn: (p: Provider) => api.updateProvider(p.id, { enabled: !p.enabled }), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (id: string) => api.deleteProvider(id), onSuccess: refresh });
  const editable = useAuth().can("providers", "edit");
  const test = useMutation({
    mutationFn: (id: string) => api.testProvider(id),
    onSuccess: (res, id) => setTestResult((t) => ({ ...t, [id]: res.ok ? `OK in ${Format.ms(res.latency_ms)}` : `Failed: ${res.detail ?? "no detail"}` })),
  });
  return (
    <>
      <Card title="Providers" actions={editable && <button className="primary small" onClick={() => setCreating(true)}>Add provider</button>}>
        <ErrorNote error={q.error || toggle.error || remove.error || test.error} />
        {q.isPending && <Loading />}
        {q.data?.items.length === 0 && <Empty action={editable && <button className="small primary" onClick={() => setCreating(true)}>Add provider</button>}>No providers yet. Bots need at least one to answer.</Empty>}
        {q.data && q.data.items.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Name</th><th>Kind</th><th>Base URL</th><th>Credentials</th><th>Status</th><th /></tr></thead>
              <tbody>
                {q.data.items.map((p) => (
                  <tr key={p.id}>
                    <td>{p.name}</td>
                    <td>{p.kind}</td>
                    <td className="mono">{p.base_url ?? Format.dash}</td>
                    <td>{p.credentials_set ? <Badge tone="ok">set: {p.credential_fields_set.join(", ")}</Badge> : <Badge tone="warn">not set</Badge>}</td>
                    <td>
                      {p.enabled ? <Badge tone="ok">enabled</Badge> : <Badge>disabled</Badge>}
                      {testResult[p.id] && <div className="hint">{testResult[p.id]}</div>}
                    </td>
                    <td>
                      {editable && <div className="row">
                        <button className="small" onClick={() => test.mutate(p.id)} disabled={test.isPending}>Test</button>
                        <button className="small" onClick={() => setReplacing(p)}>Replace credentials</button>
                        <button className="small" onClick={() => toggle.mutate(p)}>{p.enabled ? "Disable" : "Enable"}</button>
                        <ConfirmButton label="Delete" confirmLabel="Confirm" onConfirm={() => remove.mutate(p.id)} />
                      </div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {creating && <ProviderForm onClose={() => setCreating(false)} onSaved={() => { setCreating(false); void refresh(); }} />}
      {replacing && <ReplaceCredentials provider={replacing} onClose={() => setReplacing(null)} onSaved={() => { setReplacing(null); void refresh(); }} />}
    </>
  );
}

function missingRequired(kind: ProviderKind, values: Record<string, string>): string[] {
  return CREDENTIAL_FIELDS[kind].filter((f) => f.required && !(values[f.key] ?? "").trim()).map((f) => f.key);
}
function clean(values: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim() !== "").map(([k, v]) => [k, v.trim()]));
}

export function ProviderForm({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const api = useApi();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<ProviderKind>("openai");
  const [baseUrl, setBaseUrl] = useState("");
  const [creds, setCreds] = useState<Record<string, string>>({});
  const [enabled, setEnabled] = useState(true);
  const needsUrl = NEEDS_URL.includes(kind);
  const missing = missingRequired(kind, creds);
  const urlOk = !needsUrl ? baseUrl === "" || BotForm.isHttpUrl(baseUrl.trim()) : BotForm.isHttpUrl(baseUrl.trim());
  const valid = name.trim().length > 0 && name.length <= 100 && missing.length === 0 && urlOk;
  const save = useMutation({
    mutationFn: () => api.createProvider({ name: name.trim(), kind, ...(baseUrl.trim() ? { base_url: baseUrl.trim() } : {}), credentials: clean(creds), enabled }),
    onSuccess: onSaved,
  });
  return (
    <Modal title="Add provider" onClose={onClose}>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); if (valid) save.mutate(); }}>
        <TextField label="Name" value={name} onChange={setName} maxLength={100} />
        <SelectField label="Kind" value={kind} onChange={(v) => { setKind(v as ProviderKind); setCreds({}); }} options={PROVIDER_KINDS.map((k) => ({ value: k, label: k }))} />
        <TextField label={needsUrl ? "Base URL (required)" : "Base URL (optional)"} value={baseUrl} onChange={setBaseUrl} placeholder="http://localhost:11434/v1" error={baseUrl && !urlOk ? "Enter a full http(s) address." : undefined} />
        <CredentialInputs kind={kind} values={creds} onChange={setCreds} requireAll />
        <Toggle label="Enabled" checked={enabled} onChange={setEnabled} />
        <ErrorNote error={save.error} />
        <div className="row end">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary" type="submit" disabled={!valid || save.isPending}>Save provider</button>
        </div>
      </form>
    </Modal>
  );
}

function ReplaceCredentials({ provider, onClose, onSaved }: { provider: Provider; onClose: () => void; onSaved: () => void }) {
  const api = useApi();
  const [creds, setCreds] = useState<Record<string, string>>({});
  const missing = missingRequired(provider.kind, creds);
  const save = useMutation({ mutationFn: () => api.updateProvider(provider.id, { credentials: clean(creds) }), onSuccess: onSaved });
  return (
    <Modal title={`Replace credentials: ${provider.name}`} onClose={onClose}>
      <Banner tone="info">Saving replaces the whole stored set. Currently stored: {provider.credential_fields_set.join(", ") || "nothing"}. Values are never shown.</Banner>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); if (missing.length === 0) save.mutate(); }}>
        <CredentialInputs kind={provider.kind} values={creds} onChange={setCreds} requireAll />
        <ErrorNote error={save.error} />
        <div className="row end">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary" type="submit" disabled={missing.length > 0 || save.isPending}>Replace</button>
        </div>
      </form>
    </Modal>
  );
}

// ---- Prices ----

interface PriceDraft { provider_kind: ProviderKind; model_name: string; input: string; output: string; cacheRead: string; cacheWrite: string }
const BLANK_PRICE: PriceDraft = { provider_kind: "openai", model_name: "", input: "", output: "", cacheRead: "0", cacheWrite: "0" };

/** A price is a non-negative decimal with at most six places (numeric(12,6)). */
export function isPrice(text: string): boolean {
  return /^\d{1,6}(\.\d{1,6})?$/.test(text.trim());
}

function PriceTable() {
  const api = useApi();
  const qc = useQueryClient();
  const [kind, setKind] = useState("");
  const [search, setSearch] = useState("");
  const q = useQuery({ queryKey: ["prices", kind, search], queryFn: () => api.prices({ provider_kind: kind, q: search }) });
  const refresh = () => { void qc.invalidateQueries({ queryKey: ["prices"] }); };
  const [d, setD] = useState<PriceDraft>(BLANK_PRICE);
  const fields = [d.input, d.output, d.cacheRead, d.cacheWrite];
  const valid = d.model_name.trim().length > 0 && d.model_name.length <= 200 && fields.every(isPrice);
  const save = useMutation({
    mutationFn: () => api.savePrice({ provider_kind: d.provider_kind, model_name: d.model_name.trim(), input_per_mtok: d.input.trim(), output_per_mtok: d.output.trim(), cache_read_per_mtok: d.cacheRead.trim(), cache_write_per_mtok: d.cacheWrite.trim() }),
    onSuccess: () => { setD(BLANK_PRICE); refresh(); },
  });
  const remove = useMutation({ mutationFn: (id: string) => api.deletePrice(id), onSuccess: refresh });
  const importDefaults = useMutation({ mutationFn: () => api.importPrices(), onSuccess: refresh });
  const edit = (p: Price) => setD({ provider_kind: p.provider_kind, model_name: p.model_name, input: p.input_per_mtok, output: p.output_per_mtok, cacheRead: p.cache_read_per_mtok, cacheWrite: p.cache_write_per_mtok });
  const bad = (v: string) => (v !== "" && !isPrice(v) ? "Number with up to 6 decimals" : undefined);
  const editable = useAuth().can("providers", "edit");
  return (
    <>
      {editable && <Card title="Add or override a price (USD per 1M tokens)">
        <form className="grid cols-4" onSubmit={(e) => { e.preventDefault(); if (valid) save.mutate(); }}>
          <SelectField label="Provider kind" value={d.provider_kind} onChange={(v) => setD({ ...d, provider_kind: v as ProviderKind })} options={PROVIDER_KINDS.map((k) => ({ value: k, label: k }))} />
          <TextField label="Model" value={d.model_name} onChange={(v) => setD({ ...d, model_name: v })} maxLength={200} />
          <TextField label="Input" inputMode="decimal" value={d.input} onChange={(v) => setD({ ...d, input: v })} error={bad(d.input)} />
          <TextField label="Output" inputMode="decimal" value={d.output} onChange={(v) => setD({ ...d, output: v })} error={bad(d.output)} />
          <TextField label="Cache read" inputMode="decimal" value={d.cacheRead} onChange={(v) => setD({ ...d, cacheRead: v })} error={bad(d.cacheRead)} />
          <TextField label="Cache write" inputMode="decimal" value={d.cacheWrite} onChange={(v) => setD({ ...d, cacheWrite: v })} error={bad(d.cacheWrite)} />
          <div className="row filter-actions">
            <button className="primary" type="submit" disabled={!valid || save.isPending}>Save price</button>
          </div>
        </form>
        <ErrorNote error={save.error} />
      </Card>}
      <Card
        title="Price table"
        actions={editable && <button className="small" disabled={importDefaults.isPending} onClick={() => importDefaults.mutate()}>Import built-in prices</button>}
      >
        {importDefaults.data && <Banner tone="ok">Added {importDefaults.data.added}, updated {importDefaults.data.updated}, kept {importDefaults.data.kept_manual} manual prices.</Banner>}
        <div className="row bottom filter-row table-filters">
          <SelectField label="Kind" value={kind} onChange={setKind} placeholder="All kinds" options={PROVIDER_KINDS.map((k) => ({ value: k, label: k }))} />
          <TextField label="Model contains" value={search} onChange={setSearch} maxLength={100} />
        </div>
        <ErrorNote error={q.error || remove.error || importDefaults.error} />
        {q.isPending && <Loading />}
        {q.data?.items.length === 0 && <Empty>No prices match. Import the built-in prices or add one above.</Empty>}
        {q.data && q.data.items.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Kind</th><th>Model</th><th className="num">Input</th><th className="num">Output</th><th className="num">Cache read</th><th className="num">Cache write</th><th>Source</th><th /></tr></thead>
              <tbody>
                {q.data.items.map((p) => (
                  <tr key={p.id}>
                    <td>{p.provider_kind}</td>
                    <td className="mono">{p.model_name}</td>
                    <td className="num">{p.input_per_mtok}</td>
                    <td className="num">{p.output_per_mtok}</td>
                    <td className="num">{p.cache_read_per_mtok}</td>
                    <td className="num">{p.cache_write_per_mtok}</td>
                    <td><Badge tone={p.source === "manual" ? "info" : ""}>{p.source}</Badge></td>
                    <td>
                      {editable && <div className="row">
                        <button className="small" onClick={() => edit(p)}>Edit</button>
                        <ConfirmButton label="Delete" confirmLabel="Confirm" onConfirm={() => remove.mutate(p.id)} />
                      </div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
