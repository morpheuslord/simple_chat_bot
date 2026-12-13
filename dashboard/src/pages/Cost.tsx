import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { CalculatorResponse, SpendGroup, StageTokens } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { SeriesChart } from "../components/Chart";
import { BotSelect, ModelPicker } from "../components/pickers";
import { Badge, Banner, Card, CheckField, Empty, ErrorNote, Loading, PageHead, SelectField, Stat, Tabs, TextField } from "../components/ui";
import { CalculatorModel, MIX_KEYS, type CalculatorForm } from "../lib/calculator";
import { Format } from "../lib/format";
import { sentence, SPEND_GROUP } from "./copy";
import "../styles/pages.css";

export function CostPage() {
  const [tab, setTab] = useState<"actual" | "calc">("actual");
  return (
    <>
      <PageHead title="Cost analysis" subtitle="See what your bots have spent, and work out what a change of model or traffic would cost." />
      <Tabs active={tab} onChange={setTab} tabs={[{ key: "actual", label: "Actual spend" }, { key: "calc", label: "Calculator" }]} />
      {tab === "actual" ? <ActualTab /> : <CalculatorTab />}
    </>
  );
}

const GROUPS: { value: SpendGroup; label: string }[] = (Object.keys(SPEND_GROUP) as SpendGroup[]).map((value) => ({ value, label: SPEND_GROUP[value] }));

function ActualTab() {
  const api = useApi();
  const [group, setGroup] = useState<SpendGroup>("day");
  const [botId, setBotId] = useState("");
  const [tests, setTests] = useState(false);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const q = useQuery({
    queryKey: ["actual", group, botId, tests, from, to],
    queryFn: () => api.actualSpend({ group_by: group, bot_id: botId, include_tests: tests, from, to }),
  });
  const d = q.data;
  return (
    <>
      <Card title="Filters">
        <div className="row bottom filter-row">
          <SelectField label="Group by" value={group} onChange={(v) => setGroup(v as SpendGroup)} options={GROUPS} />
          <BotSelect value={botId} onChange={setBotId} allowAll />
          <TextField label="From" type="date" value={from} onChange={setFrom} />
          <TextField label="To" type="date" value={to} onChange={setTo} />
          <CheckField label="Include test runs" checked={tests} onChange={setTests} />
        </div>
      </Card>
      <ErrorNote error={q.error} />
      {q.isPending && <Loading label="Loading spend" />}
      {d && (
        <>
          {d.unpriced_models.length > 0 && <Banner tone="warn">These models have no price, so their use counts as $0: {d.unpriced_models.join(", ")}. Add a price under Providers & pricing to see the real cost.</Banner>}
          <div className="readouts">
            <Stat label="Total spend" tone="info" value={Format.usd(d.summary.total_usd)} />
            <Stat label="Answered messages" value={Format.int(d.summary.answered_messages)} />
            <Stat label="Cost per answered message" value={Format.usd(d.summary.cost_per_answered_usd)} />
            <Stat label="Spend on refusals" tone="warn" value={Format.pct(d.summary.refusal_share)} />
            <Stat label="Spend on abuse" tone="bad" value={Format.pct(d.summary.abuse_share)} />
          </div>
          {d.rows.length === 0 ? (
            <Empty action={from || to || botId || tests ? <button type="button" className="small" onClick={() => { setFrom(""); setTo(""); setBotId(""); setTests(false); }}>Clear filters</button> : undefined}>
              {from || to || botId || tests
                ? "Nothing was spent with these filters. Widen the dates or pick another bot."
                : "Nothing has been spent yet. Spend shows up here once your bots answer visitors."}
            </Empty>
          ) : (
          <Card title={`Spend by ${SPEND_GROUP[group].toLowerCase()}`}>
            <SeriesChart
              data={d.rows.map((r) => ({ label: r.label, cost: Number(r.cost_usd) || 0 }))}
              xKey="label"
              series={[{ key: "cost", label: "Cost (USD)" }]}
              format={(v) => Format.usd(v)}
              summary={`Bar chart of spend grouped by ${SPEND_GROUP[group].toLowerCase()}`}
            />
            <div className="table-wrap">
              <table>
                <thead><tr><th>{SPEND_GROUP[group]}</th><th className="num">Messages</th><th className="num">Input tokens</th><th className="num">Output tokens</th><th className="num">Cost</th></tr></thead>
                <tbody>
                  {d.rows.map((r) => (
                    <tr key={r.key}><td>{group === "stage" || group === "outcome" ? sentence(r.label) : r.label}</td><td className="num">{Format.int(r.messages)}</td><td className="num">{Format.int(r.input_tokens)}</td><td className="num">{Format.int(r.output_tokens)}</td><td className="num">{Format.usd(r.cost_usd)}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
          )}
          <div className="grid cols-2">
            <Card title="Spend today vs daily cap">
              {d.cap.length === 0 && <Empty>None of your bots has a daily spend cap. Set one in a bot's limits to stop runaway spend.</Empty>}
              {d.cap.length > 0 && <div className="table-wrap">
              <table>
                <thead><tr><th>Bot</th><th className="num">Spent today</th><th>Share of cap</th></tr></thead>
                <tbody>
                  {d.cap.map((c) => {
                    const used = Number(c.cap_usd) > 0 ? Number(c.spent_today_usd) / Number(c.cap_usd) : null;
                    return (
                      <tr key={c.bot_id}>
                        <td>{c.name}</td>
                        <td className="num">{Format.usd(c.spent_today_usd)} of {Format.usd(c.cap_usd)}</td>
                        <td>{used === null ? Format.dash : <progress value={Math.min(used, 1)} max={1} aria-label={`${Format.pct(used, 0)} of cap`} />}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              </div>}
            </Card>
            <Card title="Most costly conversations">
              {d.top_sessions.length === 0 && <Empty>No conversations in this range.</Empty>}
              {d.top_sessions.length > 0 && <div className="table-wrap">
              <table>
                <thead><tr><th>Session</th><th className="num">Messages</th><th className="num">Cost</th></tr></thead>
                <tbody>
                  {d.top_sessions.map((s) => (
                    <tr key={s.session_id}><td className="mono">{Format.shortId(s.session_id)}</td><td className="num">{s.messages}</td><td className="num">{Format.usd(s.cost_usd)}</td></tr>
                  ))}
                </tbody>
              </table>
              </div>}
            </Card>
          </div>
        </>
      )}
    </>
  );
}

const ZERO: Record<keyof StageTokens, string> = { input_tokens: "0", output_tokens: "0", cache_read_tokens: "0", model_requests: "1" };
const TOKEN_LABELS: Record<keyof StageTokens, string> = { input_tokens: "Input tokens", output_tokens: "Output tokens", cache_read_tokens: "Cache read tokens", model_requests: "Model requests" };

function CalculatorTab() {
  const api = useApi();
  const [botId, setBotId] = useState("");
  const [form, setForm] = useState<CalculatorForm>({
    conversationsPerDay: "100",
    messagesPerConversation: "5",
    mixPercent: { answered: "70", refused: "10", pleasantry: "10", blocked: "10" },
    stageTokens: { answer: { ...ZERO, input_tokens: "2500", output_tokens: "250" }, judge: { ...ZERO, input_tokens: "600", output_tokens: "40" } },
    dailyCapUsd: "",
    setups: [{ label: "Current", answer: null, judge: null }],
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [sources, setSources] = useState<Record<string, string>>({});
  const [perMessageBasis, setBasis] = useState(0);

  const loadAverages = useMutation({
    mutationFn: () => api.tokenAverages(botId || undefined),
    onSuccess: (res) => {
      const src: Record<string, string> = {};
      setForm((f) => {
        const next = { ...f, stageTokens: { ...f.stageTokens } };
        for (const s of res.stages) {
          if (s.stage === "embed_query") continue;
          src[s.stage] = s.source === "none" ? "No data yet, typed values kept" : `From ${s.source} (${s.samples} samples)`;
          if (s.source !== "none") {
            next.stageTokens[s.stage] = { input_tokens: String(s.input_tokens), output_tokens: String(s.output_tokens), cache_read_tokens: String(s.cache_read_tokens), model_requests: String(s.model_requests) };
          }
        }
        return next;
      });
      setSources(src);
    },
  });
  const calc = useMutation<CalculatorResponse>({
    mutationFn: () => {
      const e = CalculatorModel.validate(form);
      setErrors(e);
      if (Object.keys(e).length) throw new Error("invalid");
      return api.calculate(CalculatorModel.toRequest(form));
    },
  });

  const set = (patch: Partial<CalculatorForm>) => setForm((f) => ({ ...f, ...patch }));
  const canPickModels = useAuth().can("providers", "view");
  const out = calc.data?.setups ?? [];
  const current = out[0];
  const chosen = out[perMessageBasis] ?? current;

  return (
    <>
      <div className="grid cols-2 top">
        <Card title="Traffic">
          <div className="grid cols-2">
            <TextField label="Conversations per day" inputMode="numeric" value={form.conversationsPerDay} onChange={(v) => set({ conversationsPerDay: v })} error={errors.conversationsPerDay} />
            <TextField label="Messages per conversation" inputMode="numeric" value={form.messagesPerConversation} onChange={(v) => set({ messagesPerConversation: v })} error={errors.messagesPerConversation} />
          </div>
          <h3>Outcome mix (percent of messages)</h3>
          <div className="grid cols-4">
            {MIX_KEYS.map((k) => (
              <TextField key={k} label={sentence(k)} inputMode="decimal" value={form.mixPercent[k]} onChange={(v) => set({ mixPercent: { ...form.mixPercent, [k]: v } })} error={errors[`mix.${k}`]} />
            ))}
          </div>
          <div className={errors.mix ? "err" : "hint"}>Adds up to {CalculatorModel.mixTotal(form.mixPercent).toFixed(1)}% (it should be 100%). Pleasantries and blocked messages cost nothing.</div>
          <TextField label="Daily spend cap (USD, optional)" inputMode="decimal" value={form.dailyCapUsd} onChange={(v) => set({ dailyCapUsd: v })} error={errors.dailyCapUsd} hint="Used to work out how many conversations a day fit under the cap." />
        </Card>
        <Card title="Token averages per message">
          <div className="row bottom">
            <BotSelect value={botId} onChange={setBotId} label="Take averages from" allowAll />
            <button type="button" disabled={loadAverages.isPending} onClick={() => loadAverages.mutate()}>{loadAverages.isPending ? "Loading averages…" : "Use averages from traffic or tests"}</button>
          </div>
          <ErrorNote error={loadAverages.error} />
          {(["answer", "judge"] as const).map((stage) => (
            <div key={stage}>
              <h3>{stage === "answer" ? "Answer stage" : "Judge stage"} {sources[stage] && <Badge tone="info">{sources[stage]}</Badge>}</h3>
              <div className="grid cols-4">
                {(Object.keys(TOKEN_LABELS) as (keyof StageTokens)[]).map((f) => (
                  <TextField key={f} label={TOKEN_LABELS[f]} inputMode="numeric" value={form.stageTokens[stage][f]} onChange={(v) => set({ stageTokens: { ...form.stageTokens, [stage]: { ...form.stageTokens[stage], [f]: v } } })} error={errors[`tokens.${stage}.${f}`]} />
                ))}
              </div>
            </div>
          ))}
          <div className="hint">Your typed values are used when there is no traffic or test data. Loading averages replaces only the fields that have data.</div>
        </Card>
      </div>

      <Card title="Model setups to compare" actions={<button type="button" className="small" disabled={form.setups.length >= CalculatorModel.maxSetups} onClick={() => set({ setups: [...form.setups, { label: `Option ${form.setups.length}`, answer: null, judge: null }] })}>Add setup</button>}>
        <p className="hint section-note">The first setup is what you run today; the others are compared against it.</p>
        {!canPickModels && <Banner tone="info">Picking models needs view access to Providers &amp; pricing. Ask an owner for it.</Banner>}
        {errors.setups && <div className="err">{errors.setups}</div>}
        <div className="stack">
          {form.setups.map((s, i) => (
            <div key={i} className="trace-stage">
              <div className="row bottom between">
                <TextField label="Label" value={s.label} onChange={(v) => set({ setups: form.setups.map((x, j) => (j === i ? { ...x, label: v } : x)) })} error={errors[`setup.${i}.label`]} maxLength={60} />
                {form.setups.length > 1 && <button type="button" className="small" onClick={() => set({ setups: form.setups.filter((_, j) => j !== i) })}>Remove</button>}
              </div>
              <div className="grid cols-2">
                <ModelPicker label="Answer model" value={s.answer} onChange={(r) => set({ setups: form.setups.map((x, j) => (j === i ? { ...x, answer: r } : x)) })} error={errors[`setup.${i}.answer`]} />
                <ModelPicker label="Judge model (leave empty to skip the judge)" optional value={s.judge} onChange={(r) => set({ setups: form.setups.map((x, j) => (j === i ? { ...x, judge: r } : x)) })} />
              </div>
            </div>
          ))}
        </div>
        <div className="row calc-actions">
          <button type="button" className="primary" disabled={calc.isPending} onClick={() => calc.mutate()}>{calc.isPending ? "Calculating…" : "Calculate"}</button>
        </div>
        {calc.error instanceof Error && calc.error.message === "invalid" ? <div className="err" role="alert">Some fields need fixing before the estimate can run. They are marked above.</div> : <ErrorNote error={calc.error} />}
      </Card>

      {out.length > 0 && chosen && (
        <>
          {out.some((s) => s.unpriced.length > 0) && <Banner tone="warn">These models have no price, so the estimate counts them as $0: {[...new Set(out.flatMap((s) => s.unpriced))].join(", ")}.</Banner>}
          <Card title="Comparison">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Setup</th><th className="num">Per message</th><th className="num">Per conversation</th><th className="num">Per day</th><th className="num">Per month</th><th className="num">Change from current</th><th className="num">Conversations a day under the cap</th><th /></tr>
                </thead>
                <tbody>
                  {out.map((s, i) => {
                    const delta = CalculatorModel.deltaVsCurrent(current, s);
                    return (
                      <tr key={i}>
                        <td>{s.label}</td>
                        <td className="num">{Format.usd(s.cost_per_message_usd)}</td>
                        <td className="num">{Format.usd(s.cost_per_conversation_usd)}</td>
                        <td className="num">{Format.usd(s.cost_per_day_usd)}</td>
                        <td className="num">{Format.usd(s.cost_per_month_usd)}</td>
                        <td className="num">{delta === null ? Format.dash : `${delta > 0 ? "+" : ""}${Format.pct(delta)}`}</td>
                        <td className="num">{CalculatorModel.capLabel(s.conversations_per_day_at_cap)}</td>
                        <td><button type="button" className="small" onClick={() => setBasis(i)} aria-pressed={i === perMessageBasis} aria-label={`Show the breakdown for ${s.label}`}>Breakdown</button></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>
          <Card title={`Cost per stage for ${chosen.label}`}>
            <div className="table-wrap">
            <table>
              <thead><tr><th>Stage</th><th>Model</th><th className="num">Cost per call</th><th className="num">Share</th></tr></thead>
              <tbody>
                {chosen.per_stage.map((p) => (
                  <tr key={p.stage}><td>{sentence(p.stage)}</td><td className="mono">{p.model_name}</td><td className="num">{Format.usd(p.cost_per_call_usd)}</td><td className="num">{Format.pct(p.share)}</td></tr>
                ))}
              </tbody>
            </table>
            </div>
          </Card>
        </>
      )}
    </>
  );
}
