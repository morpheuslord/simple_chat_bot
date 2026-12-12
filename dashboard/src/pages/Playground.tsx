import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError } from "../api/client";
import { EXPECTED_OUTCOMES, type CompareSetup, type ExpectedOutcome, type Message, type Overrides, type TestCase, type TestRun, type TestRunDetail } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { ReadOnlyNote } from "../components/access";
import { BotSelect, ModelPicker } from "../components/pickers";
import { ReplyText } from "../components/ReplyText";
import { LabelBadge, TraceView } from "../components/Trace";
import { Badge, Card, ConfirmButton, Drawer, Empty, ErrorNote, Loading, PageHead, SelectField, Tabs, TextField, AreaField, Banner } from "../components/ui";
import { Conversation } from "../lib/conversation";
import { Format } from "../lib/format";
import { OUTCOME, RUN_STATUS } from "./copy";
import "../styles/pages.css";

type Tab = "run" | "compare" | "sets";

export function PlaygroundPage() {
  const { can } = useAuth();
  // Runs spend money, so view-only accounts only get to read test sets and past runs.
  const editable = can("playground", "edit");
  const [tab, setTab] = useState<Tab>(editable ? "run" : "sets");
  const [botId, setBotId] = useState("");
  const tabs: { key: Tab; label: string }[] = editable ? [{ key: "run", label: "Run" }, { key: "compare", label: "Compare" }, { key: "sets", label: "Test sets" }] : [{ key: "sets", label: "Test sets" }];
  return (
    <>
      <PageHead title="Model playground" subtitle="Try a bot with real models before visitors do. Test runs have their own daily spend cap.">
        <BotSelect value={botId} onChange={setBotId} />
      </PageHead>
      {!editable && <ReadOnlyNote area="playground" />}
      <Tabs active={tab} onChange={setTab} tabs={tabs} />
      {!botId ? <Empty>{can("bots", "view") ? "Choose a bot above to try it, compare models or run a test set." : "Choosing a bot needs view access to Bots. Ask an owner for it."}</Empty> : tab === "run" ? <RunTab botId={botId} /> : tab === "compare" ? <CompareTab botId={botId} /> : <SetsTab botId={botId} />}
    </>
  );
}

/** Multi-turn conversation editor. Turns alternate user and assistant text. */
function ConversationEditor({ messages, onChange }: { messages: Message[]; onChange: (m: Message[]) => void }) {
  return (
    <div className="stack">
      {messages.map((m, i) => (
        <div key={i} className="row form-row">
          <div className="role-col">
            <SelectField label="From" value={m.role} onChange={(v) => onChange(messages.map((x, j) => (j === i ? { ...x, role: v as Message["role"] } : x)))} options={[{ value: "user", label: "Visitor" }, { value: "assistant", label: "Bot" }]} />
          </div>
          <div className="grow">
            <AreaField label={`Message ${i + 1}`} rows={2} value={m.text} onChange={(v) => onChange(messages.map((x, j) => (j === i ? { ...x, text: v } : x)))} maxLength={Conversation.maxChars} />
          </div>
          {messages.length > 1 && (
            <button type="button" className="small" onClick={() => onChange(messages.filter((_, j) => j !== i))} aria-label={`Remove message ${i + 1}`}>
              Remove
            </button>
          )}
        </div>
      ))}
      <div>
        <button type="button" className="small" disabled={messages.length >= Conversation.maxMessages} onClick={() => onChange([...messages, { role: messages[messages.length - 1]?.role === "user" ? "assistant" : "user", text: "" }])}>
          Add message
        </button>
      </div>
    </div>
  );
}

function OverridesEditor({ value, onChange }: { value: Overrides; onChange: (o: Overrides) => void }) {
  return (
    <div className="grid cols-2">
      <ModelPicker label="Answer model for this run" optional value={value.answer ?? null} onChange={(r) => onChange({ ...value, answer: r })} />
      <ModelPicker label="Judge model for this run" optional value={value.judge ?? null} onChange={(r) => onChange({ ...value, judge: r })} />
    </div>
  );
}

/** Drops half-filled model refs so the API never sees an empty model name. */
function cleanOverrides(o: Overrides): Overrides {
  const ok = (r: Overrides["answer"]) => (r && r.model_name.trim() ? { ...r, model_name: r.model_name.trim() } : null);
  const out: Overrides = {};
  const a = ok(o.answer), j = ok(o.judge);
  if (a) out.answer = a;
  if (j) out.judge = j;
  return out;
}

function CapNote({ error }: { error: unknown }) {
  if (error instanceof ApiError && error.code === "test_cap_reached") return <Banner tone="warn">Test runs have used today's spend cap. Raise the cap in Settings, or try again after midnight UTC.</Banner>;
  return <ErrorNote error={error} />;
}

function RunTab({ botId }: { botId: string }) {
  const api = useApi();
  const [messages, setMessages] = useState<Message[]>([{ role: "user", text: "" }]);
  const [overrides, setOverrides] = useState<Overrides>({});
  const problem = Conversation.validate(messages);
  const run = useMutation({ mutationFn: () => api.run({ bot_id: botId, messages, overrides: cleanOverrides(overrides) }) });
  return (
    <>
      <Card title="Conversation">
        <ConversationEditor messages={messages} onChange={setMessages} />
      </Card>
      <Card title="Models for this run">
        <OverridesEditor value={overrides} onChange={setOverrides} />
        <div className="hint">Leave these empty to use the bot's saved models. Nothing you pick here changes the bot.</div>
      </Card>
      <div className="row run-bar">
        <button type="button" className="primary" disabled={!!problem || run.isPending} onClick={() => run.mutate()}>{run.isPending ? "Running…" : "Run"}</button>
        {problem && messages.some((m) => m.text) && <span className="err">{problem}</span>}
      </div>
      <CapNote error={run.error} />
      {run.isPending && <Loading label="Running the conversation" />}
      {run.data && <Card title="Result"><TraceView result={run.data} imageUrl={api.imageFileUrl} /></Card>}
    </>
  );
}

function CompareTab({ botId }: { botId: string }) {
  const api = useApi();
  const [messages, setMessages] = useState<Message[]>([{ role: "user", text: "" }]);
  const [setups, setSetups] = useState<CompareSetup[]>([{ label: "Saved models", overrides: {} }, { label: "Setup B", overrides: {} }]);
  const [openTrace, setOpenTrace] = useState<number | null>(null);
  const problem = Conversation.validate(messages);
  const labelsOk = setups.every((s) => s.label.trim()) && new Set(setups.map((s) => s.label.trim())).size === setups.length;
  const compare = useMutation({ mutationFn: () => api.compare({ bot_id: botId, messages, setups: setups.map((s) => ({ label: s.label.trim(), overrides: cleanOverrides(s.overrides) })) }) });
  const results = compare.data?.results ?? [];
  return (
    <>
      <Card title="Conversation">
        <ConversationEditor messages={messages} onChange={setMessages} />
      </Card>
      <Card title="Model setups to compare (up to 4)">
        <div className="stack">
          {setups.map((s, i) => (
            <div key={i} className="trace-stage">
              <div className="row between bottom">
                <TextField label="Label" value={s.label} onChange={(v) => setSetups(setups.map((x, j) => (j === i ? { ...x, label: v } : x)))} maxLength={60} />
                {setups.length > 1 && <button type="button" className="small" onClick={() => setSetups(setups.filter((_, j) => j !== i))}>Remove setup</button>}
              </div>
              <OverridesEditor value={s.overrides} onChange={(o) => setSetups(setups.map((x, j) => (j === i ? { ...x, overrides: o } : x)))} />
            </div>
          ))}
          <div><button type="button" className="small" disabled={setups.length >= 4} onClick={() => setSetups([...setups, { label: `Setup ${String.fromCharCode(65 + setups.length)}`, overrides: {} }])}>Add setup</button></div>
        </div>
      </Card>
      <div className="row run-bar">
        <button type="button" className="primary" disabled={!!problem || !labelsOk || compare.isPending} onClick={() => compare.mutate()}>{compare.isPending ? "Running…" : "Compare"}</button>
        {!labelsOk && <span className="err">Give every setup its own label.</span>}
      </div>
      <CapNote error={compare.error} />
      {compare.isPending && <Loading label="Running every setup" />}
      {results.length > 0 && (
        <div className="grid compare">
          {results.map((r, i) => (
            <Card key={r.label} title={r.label}>
              {r.error && <div className="banner bad" role="alert"><strong>This setup failed.</strong> {r.error}</div>}
              {r.result && (
                <div className="stack">
                  <LabelBadge label={r.result.label} />
                  <ReplyText text={r.result.reply} />
                  <dl className="kv compact">
                    <dt>Input</dt><dd>{Format.int(r.result.totals.input_tokens)}</dd>
                    <dt>Output</dt><dd>{Format.int(r.result.totals.output_tokens)}</dd>
                    <dt>Latency</dt><dd>{Format.ms(r.result.totals.latency_ms)}</dd>
                    <dt>Cost</dt><dd>{Format.usd(r.result.totals.cost_usd)}</dd>
                  </dl>
                  <button type="button" className="small" onClick={() => setOpenTrace(i)}>Full trace</button>
                </div>
              )}
            </Card>
          ))}
        </div>
      )}
      {openTrace !== null && results[openTrace]?.result && (
        <Drawer title={`Trace: ${results[openTrace]!.label}`} onClose={() => setOpenTrace(null)}>
          <TraceView result={results[openTrace]!.result!} imageUrl={api.imageFileUrl} />
        </Drawer>
      )}
    </>
  );
}

// ---- Test sets ----

function SetsTab({ botId }: { botId: string }) {
  const api = useApi();
  const qc = useQueryClient();
  const [selected, setSelected] = useState("");
  const [name, setName] = useState("");
  const sets = useQuery({ queryKey: ["test-sets", botId], queryFn: () => api.testSets(botId) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["test-sets", botId] });
  const create = useMutation({ mutationFn: () => api.createTestSet(botId, name.trim()), onSuccess: (s) => { setName(""); setSelected(s.id); void refresh(); } });
  const remove = useMutation({ mutationFn: (id: string) => api.deleteTestSet(id), onSuccess: () => { setSelected(""); void refresh(); } });
  const current = sets.data?.items.find((s) => s.id === selected);
  const editable = useAuth().can("playground", "edit");
  return (
    <>
      <Card title="Test sets">
        <p className="hint section-note">A test set is a list of questions with the outcome you expect. Run it after any change to see what broke.</p>
        {sets.isPending && <Loading label="Loading test sets" />}
        {sets.data && sets.data.items.length === 0 && (
          <Empty>{editable ? "This bot has no test sets yet. Name one below to start adding questions." : "This bot has no test sets yet."}</Empty>
        )}
        {sets.data && sets.data.items.length > 0 && <div className="row bottom filter-row">
          <SelectField label="Test set" value={selected} onChange={setSelected} placeholder="Choose a set" options={(sets.data?.items ?? []).map((s) => ({ value: s.id, label: `${s.name} (${s.case_count} ${s.case_count === 1 ? "question" : "questions"})` }))} />
          {current && editable && <ConfirmButton label="Delete set" confirmLabel="Delete set and its runs" disabled={remove.isPending} onConfirm={() => remove.mutate(current.id)} />}
        </div>}
        {editable && <form className="row bottom filter-row create-set" onSubmit={(e) => { e.preventDefault(); if (name.trim()) create.mutate(); }}>
          <TextField label="New test set" value={name} onChange={setName} maxLength={100} placeholder="Pricing questions" />
          <button className="primary" type="submit" disabled={!name.trim() || create.isPending}>Create set</button>
        </form>}
        <ErrorNote error={sets.error || create.error || remove.error} />
      </Card>
      {current && <SetDetail key={current.id} botId={botId} setId={current.id} />}
    </>
  );
}

interface CaseDraft { question: string; historyText: string; expected: ExpectedOutcome; mustMention: string; mustNotMention: string }
const BLANK_CASE: CaseDraft = { question: "", historyText: "", expected: "answered", mustMention: "", mustNotMention: "" };

function SetDetail({ botId, setId }: { botId: string; setId: string }) {
  const api = useApi();
  const qc = useQueryClient();
  const cases = useQuery({ queryKey: ["test-cases", setId], queryFn: () => api.testCases(setId) });
  const [editing, setEditing] = useState<{ id: string | null; draft: CaseDraft } | null>(null);
  const refresh = () => { void qc.invalidateQueries({ queryKey: ["test-cases", setId] }); void qc.invalidateQueries({ queryKey: ["test-sets", botId] }); };
  const remove = useMutation({ mutationFn: (id: string) => api.deleteTestCase(id), onSuccess: refresh });
  const editable = useAuth().can("playground", "edit");
  const toDraft = (c: TestCase): CaseDraft => ({ question: c.question, historyText: Conversation.formatHistory(c.history), expected: c.expected, mustMention: c.must_mention.join("\n"), mustNotMention: c.must_not_mention.join("\n") });
  return (
    <>
      <Card title="Questions" actions={editable && <button type="button" className="small" onClick={() => setEditing({ id: null, draft: BLANK_CASE })}>Add question</button>}>
        <ErrorNote error={cases.error || remove.error} />
        {cases.isPending && <Loading label="Loading questions" />}
        {cases.data?.items.length === 0 && (
          <Empty action={editable && <button type="button" className="small primary" onClick={() => setEditing({ id: null, draft: BLANK_CASE })}>Add the first question</button>}>
            This set has no questions yet. Add the questions visitors ask most, with the outcome you expect.
          </Empty>
        )}
        {cases.data && cases.data.items.length > 0 && (
          <div className="table-wrap">
            <table className="stack-table">
              <thead><tr><th>Question</th><th>Expected</th><th>Must mention</th><th>Must not mention</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {cases.data.items.map((c) => (
                  <tr key={c.id}>
                    <td className="cell-text" data-label="Question">{c.question}</td>
                    <td data-label="Expected"><Badge>{OUTCOME[c.expected] ?? c.expected}</Badge></td>
                    <td data-label="Must mention">{c.must_mention.join(", ") || <span className="muted">{Format.dash}</span>}</td>
                    <td data-label="Must not mention">{c.must_not_mention.join(", ") || <span className="muted">{Format.dash}</span>}</td>
                    <td className="cell-action">
                      {editable && <div className="row-actions">
                        <button type="button" className="small" onClick={() => setEditing({ id: c.id, draft: toDraft(c) })}>Edit</button>
                        <ConfirmButton label="Delete" confirmLabel="Confirm delete" disabled={remove.isPending} onConfirm={() => remove.mutate(c.id)} />
                      </div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {editing && <CaseEditor setId={setId} id={editing.id} initial={editing.draft} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); refresh(); }} />}
      <RunsPanel botId={botId} setId={setId} />
    </>
  );
}

function CaseEditor({ setId, id, initial, onClose, onSaved }: { setId: string; id: string | null; initial: CaseDraft; onClose: () => void; onSaved: () => void }) {
  const api = useApi();
  const [d, setD] = useState(initial);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const save = useMutation({
    mutationFn: () => {
      const e = Conversation.validateCase(d);
      setErrors(e);
      if (Object.keys(e).length) throw new Error("invalid");
      const body = Conversation.toCaseInput(d);
      return id ? api.updateTestCase(id, body) : api.createTestCase(setId, body);
    },
    onSuccess: onSaved,
  });
  const patch = (p: Partial<CaseDraft>) => setD((x) => ({ ...x, ...p }));
  return (
    <Drawer title={id ? "Edit question" : "New question"} onClose={onClose}>
      <div className="stack">
        <AreaField label="Question" rows={3} value={d.question} onChange={(v) => patch({ question: v })} error={errors.question} maxLength={Conversation.maxChars} />
        <AreaField label="Earlier messages (optional)" rows={3} value={d.historyText} onChange={(v) => patch({ historyText: v })} error={errors.history} hint={'One message per line, starting with "user:" or "assistant:".'} />
        <SelectField label="Expected outcome" value={d.expected} onChange={(v) => patch({ expected: v as ExpectedOutcome })} options={EXPECTED_OUTCOMES.map((o) => ({ value: o, label: OUTCOME[o] }))} />
        <AreaField label="Must mention (one phrase per line)" rows={2} value={d.mustMention} onChange={(v) => patch({ mustMention: v })} error={errors.phrases} />
        <AreaField label="Must not mention (one phrase per line)" rows={2} value={d.mustNotMention} onChange={(v) => patch({ mustNotMention: v })} />
        {save.error && !(save.error instanceof ApiError) ? <div className="err" role="alert">Some fields need fixing before you can save. They are marked above.</div> : <ErrorNote error={save.error} />}
        <div className="row end">
          <button type="button" onClick={onClose}>Cancel</button>
          <button type="button" className="primary" disabled={save.isPending} onClick={() => save.mutate()}>{save.isPending ? "Saving…" : "Save question"}</button>
        </div>
      </div>
    </Drawer>
  );
}

const ACTIVE: TestRun["status"][] = ["queued", "running"];
const statusTone = (s: TestRun["status"]) => (s === "done" ? "ok" : s === "failed" ? "bad" : s === "cancelled" ? "warn" : "info");

function RunsPanel({ botId, setId }: { botId: string; setId: string }) {
  const api = useApi();
  const qc = useQueryClient();
  const [overrides, setOverrides] = useState<Overrides>({});
  const [openRun, setOpenRun] = useState<string | null>(null);
  const runs = useQuery({
    queryKey: ["test-runs", setId],
    queryFn: () => api.testRuns({ test_set_id: setId, limit: 50 }),
    refetchInterval: (q) => (q.state.data?.items.some((r) => ACTIVE.includes(r.status)) ? 3000 : false),
  });
  const start = useMutation({ mutationFn: () => api.startTestRun(setId, cleanOverrides(overrides)), onSuccess: (r) => { setOpenRun(r.id); void qc.invalidateQueries({ queryKey: ["test-runs", setId] }); } });
  const editable = useAuth().can("playground", "edit");
  return (
    <>
      {editable && <Card title="Run this set">
        <OverridesEditor value={overrides} onChange={setOverrides} />
        <div className="row"><button type="button" className="primary" disabled={start.isPending} onClick={() => start.mutate()}>{start.isPending ? "Starting…" : "Start run"}</button></div>
        <CapNote error={start.error} />
      </Card>}
      <Card title="Past runs">
        <ErrorNote error={runs.error} />
        {runs.isPending && <Loading label="Loading past runs" />}
        {runs.data?.items.length === 0 && <Empty>{editable ? "This set has not been run yet. Start a run above to see how the bot does." : "This set has not been run yet."}</Empty>}
        {runs.data && runs.data.items.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Started</th><th>Status</th><th>Models</th><th className="num">Passed</th><th className="num">Average input tokens</th><th className="num">Average output tokens</th><th className="num">Total cost</th><th className="num">Average cost</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {runs.data.items.map((r) => (
                  <tr key={r.id}>
                    <td>{Format.dateTime(r.started_at)}</td>
                    <td><Badge tone={statusTone(r.status)}>{RUN_STATUS[r.status]}</Badge></td>
                    <td className="mono">{[r.overrides.answer?.model_name, r.overrides.judge?.model_name].filter(Boolean).join(" / ") || <span className="muted">Bot's saved models</span>}</td>
                    <td className="num">{r.totals.passed}/{r.totals.cases}</td>
                    <td className="num">{Format.int(r.totals.avg_input_tokens)}</td>
                    <td className="num">{Format.int(r.totals.avg_output_tokens)}</td>
                    <td className="num">{Format.usd(r.totals.cost_usd)}</td>
                    <td className="num">{Format.usd(r.totals.avg_cost_usd)}</td>
                    <td><button type="button" className="small" onClick={() => setOpenRun(r.id)}>Results</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {openRun && <RunDrawer id={openRun} botId={botId} onClose={() => setOpenRun(null)} />}
    </>
  );
}

export function RunDrawer({ id, onClose }: { id: string; botId: string; onClose: () => void }) {
  const api = useApi();
  const qc = useQueryClient();
  const [trace, setTrace] = useState<string | null>(null);
  // Poll the cheap run row while it is queued or running; fetch the results once it has finished.
  const status = useQuery({
    queryKey: ["test-run-status", id],
    queryFn: () => api.testRun(id, false),
    refetchInterval: (query) => (query.state.data && !ACTIVE.includes(query.state.data.status) ? false : 2500),
  });
  const finished = !!status.data && !ACTIVE.includes(status.data.status);
  const detail = useQuery({
    queryKey: ["test-run", id, status.data?.status],
    queryFn: () => api.testRun(id, true),
    enabled: finished,
  });
  const cancel = useMutation({ mutationFn: () => api.cancelTestRun(id), onSuccess: () => qc.invalidateQueries({ queryKey: ["test-run-status", id] }) });
  const editable = useAuth().can("playground", "edit");
  const q = finished ? detail : status;
  const run: TestRunDetail | undefined = finished ? detail.data ?? status.data : status.data;
  const selected = run?.results.find((r) => r.id === trace);
  return (
    <Drawer title="Test run" onClose={onClose}>
      <ErrorNote error={q.error || cancel.error} />
      {q.isPending && <Loading label="Loading the run" />}
      {run && (
        <div className="stack">
          <div className="row">
            <Badge tone={statusTone(run.status)}>{RUN_STATUS[run.status]}</Badge>
            <span>{run.totals.passed} passed, {run.totals.failed} failed of {run.totals.cases}</span>
            <span>Cost {Format.usd(run.totals.cost_usd)}</span>
            {editable && ACTIVE.includes(run.status) && <button type="button" className="small" disabled={cancel.isPending} onClick={() => cancel.mutate()}>Cancel run</button>}
          </div>
          {run.status === "failed" && <Banner tone="warn">The run stopped before every question was asked, usually because test runs used today's spend cap. The results so far are kept below.</Banner>}
          {ACTIVE.includes(run.status) && run.results.length === 0 && <Loading label="Waiting for the first answers" />}
          <div className="table-wrap">
          <table>
            <thead><tr><th>Result</th><th>Question</th><th>Reply type</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>
              {run.results.map((r) => (
                <tr key={r.id}>
                  <td>{r.passed === null ? <Badge>Not checked</Badge> : r.passed ? <Badge tone="ok">Passed</Badge> : <Badge tone="bad">Failed</Badge>}</td>
                  <td className="cell-text">{r.question}</td>
                  <td><LabelBadge label={r.label} /></td>
                  <td>{r.trace && <button type="button" className="small" onClick={() => setTrace(r.id === trace ? null : r.id)}>{r.id === trace ? "Hide" : "Trace"}</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          {selected?.trace && <TraceView result={selected.trace} imageUrl={api.imageFileUrl} />}
        </div>
      )}
    </Drawer>
  );
}
