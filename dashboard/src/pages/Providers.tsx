import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { PROVIDER_KINDS, type ModelInUse, type Price, type PriceCatalog, type Provider, type ProviderKind } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { ReadOnlyNote } from "../components/access";
import { Badge, Banner, Card, ConfirmButton, Empty, ErrorNote, Loading, Modal, PageHead, SelectField, Tabs, TextField, Toggle } from "../components/ui";
import { BotForm } from "../lib/botForm";
import { Format } from "../lib/format";
import { CREDENTIAL_LABEL, PROVIDER_KIND, providerKind } from "./copy";
import "../styles/pages.css";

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
      <PageHead title="Providers & pricing" subtitle="Connect the model services your bots use, and set what each model costs. Saved keys are never shown again." />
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
          label={`${CREDENTIAL_LABEL[f.key] ?? f.key} (${f.key})${f.required || !requireAll ? "" : ", optional"}`}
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
    onSuccess: (res, id) => setTestResult((t) => ({ ...t, [id]: res.ok ? `Connected in ${Format.ms(res.latency_ms)}` : `Could not connect: ${res.detail ?? "the provider gave no reason"}. Check the key and address, then test again.` })),
  });
  return (
    <>
      <Card title="Providers" actions={editable && <button type="button" className="primary small" onClick={() => setCreating(true)}>Add provider</button>}>
        <ErrorNote error={q.error || toggle.error || remove.error || test.error} />
        {q.isPending && <Loading label="Loading providers" />}
        {q.data?.items.length === 0 && (
          <Empty action={editable && <button type="button" className="small primary" onClick={() => setCreating(true)}>Add provider</button>}>
            {editable ? "No providers yet. Add one with its API key so your bots can answer." : "No providers yet. Bots need at least one to answer."}
          </Empty>
        )}
        {q.data && q.data.items.length > 0 && (
          <div className="table-wrap">
            <table className="stack-table">
              <thead><tr><th>Name</th><th>Service</th><th>Address</th><th>Keys</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {q.data.items.map((p) => (
                  <tr key={p.id}>
                    <td data-label="Name">{p.name}</td>
                    <td data-label="Service">{providerKind(p.kind)}</td>
                    <td className="mono" data-label="Address">{p.base_url ?? <span className="muted">Default</span>}</td>
                    <td data-label="Keys">{p.credentials_set ? <Badge tone="ok">Fields set: {p.credential_fields_set.join(", ")}</Badge> : <Badge tone="warn">No keys saved</Badge>}</td>
                    <td data-label="Status">
                      <div className="status-cell">
                        {p.enabled ? <Badge tone="ok">Enabled</Badge> : <Badge>Disabled</Badge>}
                        {testResult[p.id] && <div className="hint" role="status">{testResult[p.id]}</div>}
                      </div>
                    </td>
                    <td className="cell-action">
                      {editable && <div className="row-actions">
                        <button type="button" className="small" onClick={() => test.mutate(p.id)} disabled={test.isPending}>{test.isPending && test.variables === p.id ? "Testing…" : "Test"}</button>
                        <button type="button" className="small" onClick={() => setReplacing(p)}>Replace credentials</button>
                        <button type="button" className="small" disabled={toggle.isPending} onClick={() => toggle.mutate(p)}>{p.enabled ? "Disable" : "Enable"}</button>
                        <ConfirmButton label="Delete" confirmLabel="Confirm delete" disabled={remove.isPending} onConfirm={() => remove.mutate(p.id)} />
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
        <TextField label="Name" value={name} onChange={setName} maxLength={100} placeholder="Main OpenAI account" hint="Only you see this name; it helps you tell providers apart." />
        <SelectField label="Service" value={kind} onChange={(v) => { setKind(v as ProviderKind); setCreds({}); }} options={PROVIDER_KINDS.map((k) => ({ value: k, label: PROVIDER_KIND[k] }))} />
        <TextField label={needsUrl ? "Address (required)" : "Address (optional)"} value={baseUrl} onChange={setBaseUrl} placeholder="http://localhost:11434/v1" hint={needsUrl ? "Where the service listens, including /v1 if it needs it." : "Leave empty to use the service's own address."} error={baseUrl && !urlOk ? "Enter the full address, starting with https:// or http://." : undefined} />
        <CredentialInputs kind={kind} values={creds} onChange={setCreds} requireAll />
        <Toggle label="Bots can use this provider" checked={enabled} onChange={setEnabled} />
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
      <Banner tone="info">Saving replaces every stored key for this provider. Stored now: {provider.credential_fields_set.join(", ") || "nothing"}. Stored values are never shown.</Banner>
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
  const revert = useMutation({ mutationFn: (id: string) => api.revertPrice(id), onSuccess: refresh });
  const importDefaults = useMutation({ mutationFn: () => api.importPrices(), onSuccess: refresh });
  const catalog = useQuery({ queryKey: ["prices", "catalog"], queryFn: () => api.priceCatalog() });
  const editable = useAuth().can("providers", "edit");
  const suggestions = useQuery({
    queryKey: ["prices", "suggest", d.provider_kind, d.model_name],
    queryFn: () => api.catalogModels({ provider_kind: d.provider_kind, q: d.model_name.trim() }),
    enabled: editable,
  });
  const edit = (p: Price) => setD({ provider_kind: p.provider_kind, model_name: p.model_name, input: p.input_per_mtok, output: p.output_per_mtok, cacheRead: p.cache_read_per_mtok, cacheWrite: p.cache_write_per_mtok });
  const fill = (m: ModelInUse) => setD({ ...BLANK_PRICE, provider_kind: (PROVIDER_KINDS as readonly string[]).includes(m.provider_kind) ? (m.provider_kind as ProviderKind) : "openai", model_name: m.model_name });
  const bad = (v: string) => (v !== "" && !isPrice(v) ? "Enter a price such as 2.50, with up to 6 decimals." : undefined);
  return (
    <>
      <CatalogCard catalog={catalog.data} error={catalog.error} editable={editable} onRefreshed={refresh} />
      <ModelsInUse editable={editable} catalog={catalog.data} onSetPrice={fill} onRevert={(id) => revert.mutate(id)} />
      {editable && <Card title="Set a price by hand (USD per million tokens)">
        <form className="grid cols-4" onSubmit={(e) => { e.preventDefault(); if (valid) save.mutate(); }}>
          <SelectField label="Service" value={d.provider_kind} onChange={(v) => setD({ ...d, provider_kind: v as ProviderKind })} options={PROVIDER_KINDS.map((k) => ({ value: k, label: PROVIDER_KIND[k] }))} />
          <TextField label="Model" value={d.model_name} onChange={(v) => setD({ ...d, model_name: v })} maxLength={200} list="catalog-models" autoComplete="off" hint="Suggestions come from the genai-prices catalog." />
          <datalist id="catalog-models">
            {suggestions.data?.items.map((m) => <option key={m.model_name} value={m.model_name}>{`$${m.input_per_mtok} in / $${m.output_per_mtok} out`}</option>)}
          </datalist>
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
        actions={editable && <button type="button" className="small" disabled={importDefaults.isPending} onClick={() => importDefaults.mutate()}>{importDefaults.isPending ? "Importing…" : "Import all catalog prices"}</button>}
      >
        {importDefaults.data && <Banner tone="ok">Added {importDefaults.data.added} and updated {importDefaults.data.updated} prices. Your {importDefaults.data.kept_manual} hand-set prices were left as they are.</Banner>}
        <div className="row bottom filter-row table-filters">
          <SelectField label="Service" value={kind} onChange={setKind} placeholder="All services" options={PROVIDER_KINDS.map((k) => ({ value: k, label: PROVIDER_KIND[k] }))} />
          <TextField label="Model contains" value={search} onChange={setSearch} maxLength={100} />
        </div>
        <ErrorNote error={q.error || remove.error || importDefaults.error || revert.error} />
        {q.isPending && <Loading label="Loading prices" />}
        {q.data?.items.length === 0 && (
          <Empty action={kind || search ? <button type="button" className="small" onClick={() => { setKind(""); setSearch(""); }}>Clear filters</button> : undefined}>
            {kind || search ? "No saved prices match these filters." : "No saved prices yet."} Models without a row here still use the catalog price automatically.
          </Empty>
        )}
        {q.data && q.data.items.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Service</th><th>Model</th><th className="num">Input</th><th className="num">Output</th><th className="num">Cache read</th><th className="num">Cache write</th><th>Source</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {q.data.items.map((p) => (
                  <tr key={p.id}>
                    <td>{providerKind(p.provider_kind)}</td>
                    <td className="mono">{p.model_name}</td>
                    <td className="num">{p.input_per_mtok}</td>
                    <td className="num">{p.output_per_mtok}</td>
                    <td className="num">{p.cache_read_per_mtok}</td>
                    <td className="num">{p.cache_write_per_mtok}</td>
                    <td><SourceBadge state={p.source === "manual" ? "manual" : "auto"} catalog={catalog.data} /></td>
                    <td>
                      {editable && <div className="row-actions">
                        <button type="button" className="small" onClick={() => edit(p)}>Edit</button>
                        {p.source === "manual" && <button type="button" className="small" disabled={revert.isPending} onClick={() => revert.mutate(p.id)}>Revert to auto</button>}
                        <ConfirmButton label="Delete" confirmLabel="Confirm delete" disabled={remove.isPending} onConfirm={() => remove.mutate(p.id)} />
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

/** Where a price comes from, in words: the catalog (and when it was fetched), a manual override, or nothing. */
export function SourceBadge({ state, catalog }: { state: ModelInUse["state"]; catalog?: PriceCatalog }) {
  if (state === "manual") return <Badge tone="info">Manual override</Badge>;
  if (state === "missing") return <Badge tone="bad">Missing price</Badge>;
  const when = catalog?.origin === "remote" ? `updated ${Format.dateTime(catalog.fetched_at)}` : `built-in genai-prices ${catalog?.bundled_version ?? ""}`.trim();
  return (
    <span title="From the genai-prices catalog">
      <Badge tone="ok">Auto</Badge> <span className="hint">{when}</span>
    </span>
  );
}

function CatalogCard({ catalog, error, editable, onRefreshed }: { catalog?: PriceCatalog; error: unknown; editable: boolean; onRefreshed: () => void }) {
  const api = useApi();
  const qc = useQueryClient();
  const canSettings = useAuth().can("settings", "edit");
  const refreshNow = useMutation({ mutationFn: () => api.refreshPriceCatalog(), onSuccess: onRefreshed });
  const toggle = useMutation({
    mutationFn: (on: boolean) => api.updateSettings({ auto_price_updates: on }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["prices", "catalog"] }); void qc.invalidateQueries({ queryKey: ["settings"] }); },
  });
  const failed = catalog?.last_error;
  return (
    <Card
      title="Automatic prices"
      actions={editable && <button type="button" className="small" disabled={refreshNow.isPending} onClick={() => refreshNow.mutate()}>{refreshNow.isPending ? "Refreshing…" : "Refresh now"}</button>}
    >
      <ErrorNote error={error || refreshNow.error || toggle.error} />
      {!catalog && !error && <Loading label="Loading the price catalog" />}
      {catalog && (
        <div className="stack">
          <p>
            Models without a manual price use the <a href="https://github.com/pydantic/genai-prices" target="_blank" rel="noreferrer">genai-prices</a> catalog
            {" "}({catalog.models} models).{" "}
            {catalog.origin === "remote" ? <>Catalog downloaded {Format.dateTime(catalog.fetched_at)}.</> : <>Using the data built into genai-prices {catalog.bundled_version}; no newer list has been downloaded yet.</>}
            {catalog.last_success_at && <> Last successful check {Format.dateTime(catalog.last_success_at)}.</>}
          </p>
          {failed && <Banner tone="warn">The last refresh ({Format.dateTime(catalog.last_attempt_at)}) failed: {failed} The previous prices are still in use.</Banner>}
          {!failed && refreshNow.isSuccess && <Banner tone="ok">Prices are up to date.</Banner>}
          {canSettings ? (
            <Toggle label="Update prices automatically every day" checked={catalog.auto_update} onChange={(on) => toggle.mutate(on)} />
          ) : (
            <p className="hint">Automatic daily updates are {catalog.auto_update ? "on" : "off"}.</p>
          )}
          {!catalog.auto_update && <p className="hint">Automatic updates are off, which suits an install without internet. Refresh now still checks once when you press it.</p>}
        </div>
      )}
    </Card>
  );
}

function ModelsInUse({ editable, catalog, onSetPrice, onRevert }: { editable: boolean; catalog?: PriceCatalog; onSetPrice: (m: ModelInUse) => void; onRevert: (id: string) => void }) {
  const api = useApi();
  const q = useQuery({ queryKey: ["prices", "in-use"], queryFn: () => api.modelsInUse() });
  const missing = q.data?.items.filter((m) => m.state === "missing").length ?? 0;
  return (
    <Card title="Models in use">
      <ErrorNote error={q.error} />
      {q.isPending && <Loading label="Loading models in use" />}
      {missing > 0 && <Banner tone="warn">{missing === 1 ? "1 model has" : `${missing} models have`} no price. The catalog does not know {missing === 1 ? "it" : "them"}, so enter a price by hand or {missing === 1 ? "its" : "their"} cost counts as zero.</Banner>}
      {q.data?.items.length === 0 && <Empty>No bot uses a model yet, and nothing ran in the last 30 days. Models appear here once a bot has one picked.</Empty>}
      {q.data && q.data.items.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Service</th><th>Model</th><th>Used by</th><th className="num">Input</th><th className="num">Output</th><th>Price</th><th /></tr></thead>
            <tbody>
              {q.data.items.map((m) => (
                <tr key={`${m.provider_kind}/${m.model_name}`}>
                  <td>{providerKind(m.provider_kind)}</td>
                  <td className="mono">{m.model_name}</td>
                  <td>{m.bots.length ? m.bots.join(", ") : <span className="hint">Recent traffic only</span>}</td>
                  <td className="num">{m.input_per_mtok ?? Format.dash}</td>
                  <td className="num">{m.output_per_mtok ?? Format.dash}</td>
                  <td><SourceBadge state={m.state} catalog={catalog} /></td>
                  <td>
                    {editable && <div className="row-actions">
                      {m.state === "missing" && <button type="button" className="small primary" onClick={() => onSetPrice(m)}>Set price</button>}
                      {m.state === "manual" && m.price_id && <button type="button" className="small" onClick={() => onRevert(m.price_id!)}>Revert to auto</button>}
                    </div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
