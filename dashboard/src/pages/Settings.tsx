import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { Settings } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { ReadOnlyNote } from "../components/access";
import { Badge, Banner, ConfirmButton, ErrorNote, FormSection, Loading, PageHead, SelectField, TextField, Toggle } from "../components/ui";
import { LIMIT_RANGES } from "../lib/botForm";
import { Format } from "../lib/format";
import "../styles/pages.css";

type Policy = Settings["gateway_policy"];
type Enforcement = Policy["enforcement"];
interface PolicyField {
  key: Exclude<keyof Policy, "ban_escalation_hours" | "enforcement">;
  label: string;
  min: number;
  max: number;
  /** Which form section the field sits in. */
  group: "score" | "graded";
  hint?: string;
  /** Accepts a fraction such as 0.5 instead of a whole number. */
  decimal?: boolean;
}
/** Bounds match the server's GatewayPolicy form, so a value the form accepts is one the server accepts. */
const POLICY_FIELDS: PolicyField[] = [
  { key: "score_half_life_minutes", label: "Score half-life (minutes)", min: 1, max: 10080, group: "score" },
  { key: "warn_at", label: "Warn at score", min: 1, max: 1000, group: "score" },
  { key: "throttle_at", label: "Throttle at score", min: 1, max: 1000, group: "score" },
  { key: "ban_at", label: "Temporary ban at score", min: 1, max: 1000, group: "score" },
  { key: "throttle_seconds", label: "Throttle: seconds between messages", min: 1, max: 3600, group: "score" },
  { key: "permanent_flag_after", label: "Temporary bans before a permanent-ban review", min: 1, max: 100, group: "score" },
  { key: "permanent_flag_window_days", label: "Counted over this many days", min: 1, max: 365, group: "score" },
  { key: "soft_score_cap", label: "Soft signal cap", min: 1, max: 1000, group: "graded", hint: "Off-topic, sensitive or too-fast messages alone can raise a score this far and no further. Keep it below the ban score." },
  { key: "hard_points_for_ban", label: "Hard points needed to ban", min: 1, max: 1000, group: "graded", hint: "Points from forged headers, failed human checks or tampering needed inside the window before anyone is banned." },
  { key: "medium_events_for_ban", label: "Medium signals needed to ban", min: 1, max: 100, group: "graded", hint: "Or this many abusive or instruction-override messages inside the window." },
  { key: "signal_window_s", label: "Evidence window (seconds)", min: 60, max: 604800, group: "graded", hint: "How far back hard and medium signals count. 3600 is one hour." },
  { key: "trusted_after_replies", label: "Good replies before trust", min: 1, max: 1000, group: "graded", hint: "Visitors who got this many normal answers in the last day are trusted." },
  { key: "trusted_point_factor", label: "Trusted point factor", min: 0, max: 1, group: "graded", decimal: true, hint: "Soft and medium points for trusted visitors are multiplied by this, from 0 to 1. Hard points always count in full." },
];
/** Used when the server does not send a field yet, so the form still loads. */
const POLICY_DEFAULTS: Partial<Record<PolicyField["key"], number>> = {
  soft_score_cap: 30,
  hard_points_for_ban: 10,
  medium_events_for_ban: 4,
  signal_window_s: 3600,
  trusted_after_replies: 5,
  trusted_point_factor: 0.5,
};
const ENFORCEMENT_OPTIONS: { value: Enforcement; label: string }[] = [
  { value: "enforce", label: "Enforce: ban when the evidence is there" },
  { value: "monitor", label: "Monitor only: record who would be banned without banning anyone" },
];
/** Ban lengths for repeat offences: up to 6 steps, each at most a year in hours (server GatewayPolicy). */
const ESCALATION = { maxSteps: 6, maxHours: 24 * 365 } as const;
const LIMIT_FIELDS = ["max_message_chars", "messages_per_session", "bot_messages_per_minute", "daily_spend_cap_usd", "history_turns", "max_output_tokens", "answer_timeout_s"] as const;
const LIMIT_LABELS: Record<(typeof LIMIT_FIELDS)[number], string> = {
  max_message_chars: "Max message length (characters)",
  messages_per_session: "Messages per session",
  bot_messages_per_minute: "Bot messages per minute",
  daily_spend_cap_usd: "Daily spend cap (USD)",
  history_turns: "History turns sent to the model",
  max_output_tokens: "Max output tokens",
  answer_timeout_s: "Answer timeout (seconds)",
};

export interface SettingsDraft {
  policy: Record<string, string>;
  enforcement: Enforcement;
  escalation: string;
  answerMode: Settings["answer_mode"];
  testCap: string;
  limits: Record<string, string>;
  requireTotp: boolean;
}

/** Settings form logic: validation and conversion kept out of the component. */
export class SettingsForm {
  static fromSettings(s: Settings): SettingsDraft {
    return {
      policy: Object.fromEntries(POLICY_FIELDS.map((f) => [f.key, String(s.gateway_policy[f.key] ?? POLICY_DEFAULTS[f.key] ?? "")])),
      enforcement: s.gateway_policy.enforcement === "monitor" ? "monitor" : "enforce",
      escalation: s.gateway_policy.ban_escalation_hours.join(", "),
      answerMode: s.answer_mode,
      testCap: s.test_spend_cap_usd,
      limits: Object.fromEntries(LIMIT_FIELDS.map((k) => [k, String(s.defaults.limits[k])])),
      requireTotp: s.require_totp,
    };
  }

  static parseEscalation(text: string): number[] | null {
    const parts = text.split(",").map((p) => p.trim()).filter(Boolean);
    if (parts.length < 1 || parts.length > ESCALATION.maxSteps) return null;
    const nums = parts.map(Number);
    return nums.every((n) => Number.isInteger(n) && n >= 1 && n <= ESCALATION.maxHours) ? nums : null;
  }

  static validate(d: SettingsDraft): Record<string, string> {
    const e: Record<string, string> = {};
    for (const f of POLICY_FIELDS) {
      const text = (d.policy[f.key] ?? "").trim();
      const n = Number(text);
      if (f.decimal) {
        if (!/^\d+(\.\d{1,2})?$/.test(text) || n < f.min || n > f.max) e[f.key] = `Enter a number from ${f.min} to ${f.max}, such as 0.5.`;
      } else if (text === "" || !Number.isInteger(n) || n < f.min || n > f.max) e[f.key] = `Enter a whole number from ${f.min} to ${f.max}.`;
    }
    const w = Number(d.policy.warn_at), t = Number(d.policy.throttle_at), b = Number(d.policy.ban_at);
    if (!e.warn_at && !e.throttle_at && !(w < t)) e.throttle_at = "Set this above the warn score.";
    if (!e.throttle_at && !e.ban_at && !(t < b)) e.ban_at = "Set this above the throttle score.";
    if (!e.throttle_at && !e.soft_score_cap && Number(d.policy.soft_score_cap) < t) e.soft_score_cap = "Set this at or above the throttle score.";
    if (!e.ban_at && !e.soft_score_cap && Number(d.policy.soft_score_cap) >= b) e.soft_score_cap = "Set this below the ban score, so off-topic questions alone never ban anyone.";
    if (!SettingsForm.parseEscalation(d.escalation)) e.escalation = "Enter up to 6 whole hours from 1 to 8760, separated by commas, such as 1, 24, 168.";
    if (!/^\d{1,6}(\.\d{1,6})?$/.test(d.testCap.trim())) e.testCap = "Enter an amount such as 1.00. Use 0 to turn test runs off.";
    for (const k of LIMIT_FIELDS) {
      const text = d.limits[k]!.trim();
      if (k === "daily_spend_cap_usd") {
        if (!/^\d{1,6}(\.\d{1,2})?$/.test(text) || Number(text) <= 0 || Number(text) > 100000) e[`limits.${k}`] = "Enter an amount above 0, up to 100000, such as 2.00.";
      } else {
        const { min, max } = LIMIT_RANGES[k];
        if (!/^\d{1,6}$/.test(text) || Number(text) < min || Number(text) > max) e[`limits.${k}`] = `Enter a whole number from ${min} to ${max}.`;
      }
    }
    return e;
  }

  static toPatch(d: SettingsDraft, current: Settings) {
    return {
      gateway_policy: {
        ...current.gateway_policy,
        ...Object.fromEntries(POLICY_FIELDS.map((f) => [f.key, Number(d.policy[f.key])])),
        enforcement: d.enforcement,
        ban_escalation_hours: SettingsForm.parseEscalation(d.escalation) ?? current.gateway_policy.ban_escalation_hours,
      },
      answer_mode: d.answerMode,
      require_totp: d.requireTotp,
      test_spend_cap_usd: Number(d.testCap).toFixed(2),
      defaults: {
        limits: {
          max_message_chars: Number(d.limits.max_message_chars),
          messages_per_session: Number(d.limits.messages_per_session),
          bot_messages_per_minute: Number(d.limits.bot_messages_per_minute),
          daily_spend_cap_usd: Number(d.limits.daily_spend_cap_usd).toFixed(2),
          history_turns: Number(d.limits.history_turns),
          max_output_tokens: Number(d.limits.max_output_tokens),
          answer_timeout_s: Number(d.limits.answer_timeout_s),
        },
      },
    };
  }
}

export function SettingsPage() {
  const api = useApi();
  const q = useQuery({ queryKey: ["settings"], queryFn: () => api.settings() });
  if (q.isPending) return <Loading label="Loading settings" />;
  if (!q.data)
    return (
      <>
        <PageHead title="Settings" subtitle="Settings could not be loaded, so nothing here can be changed right now." />
        <ErrorNote error={q.error} />
        <div className="row">
          <button type="button" className="small" disabled={q.isFetching} onClick={() => void q.refetch()}>
            {q.isFetching ? "Trying again…" : "Try again"}
          </button>
        </div>
      </>
    );
  return <SettingsEditor settings={q.data} />;
}

function EnvStatus({ label, set, value }: { label: string; set?: boolean; value?: string }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{value !== undefined ? <span className="mono">{value || Format.dash}</span> : set ? <Badge tone="ok">Set</Badge> : <Badge tone="bad">Not set</Badge>}</dd>
    </>
  );
}

function SettingsEditor({ settings }: { settings: Settings }) {
  const api = useApi();
  const qc = useQueryClient();
  const [d, setD] = useState<SettingsDraft>(() => SettingsForm.fromSettings(settings));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState(false);
  const save = useMutation({
    mutationFn: () => {
      const e = SettingsForm.validate(d);
      setErrors(e);
      if (Object.keys(e).length) throw new Error("invalid");
      return api.updateSettings(SettingsForm.toPatch(d, settings));
    },
    onSuccess: (s) => { qc.setQueryData(["settings"], s); setSaved(true); },
  });
  const rotate = useMutation({ mutationFn: () => api.rotateKeys() });
  const env = settings.environment;
  const editable = useAuth().can("settings", "edit");
  const setPolicy = (k: string, v: string) => { setSaved(false); setD((x) => ({ ...x, policy: { ...x.policy, [k]: v } })); };
  return (
    <>
      <PageHead title="Settings" subtitle="How the whole install behaves. Nothing changes until you save.">
        {editable && <button className="primary" disabled={save.isPending} onClick={() => save.mutate()}>{save.isPending ? "Saving…" : "Save settings"}</button>}
      </PageHead>
      {!editable && <ReadOnlyNote area="settings" />}
      {saved && <Banner tone="ok">Settings saved. They apply to new messages from now on.</Banner>}
      {save.error instanceof Error && save.error.message === "invalid" ? <Banner tone="bad">Some fields need fixing before you can save. They are marked below.</Banner> : <ErrorNote error={save.error} />}

      {/* A disabled fieldset turns every field and button below read-only in one place. */}
      <fieldset className="sections" disabled={!editable}>
        <FormSection title="Environment" description="Read from the server's environment file, so change these there. Secret values never reach the dashboard; you only see whether they are set.">
          <dl className="kv">
            <EnvStatus label="Chat domain" value={env.chat_domain} />
            <EnvStatus label="Retention (days)" value={String(env.retention_days)} />
            <EnvStatus label="Turnstile site key" value={env.turnstile_site_key} />
            <EnvStatus label="Turnstile secret" set={env.turnstile_secret_set} />
            <EnvStatus label="Master key" set={env.master_key_set} />
            <EnvStatus label="Cloudflare Access" set={env.cloudflare_access_enabled} />
          </dl>
        </FormSection>

        <FormSection title="Dashboard sign-in" description="Two-factor sign-in is optional by default: people without it can skip it when they log in. Requiring it is strongly recommended when the dashboard is reachable from outside your LAN.">
          <Toggle
            label="Require two-factor for every user"
            checked={d.requireTotp}
            onChange={(requireTotp) => { setSaved(false); setD({ ...d, requireTotp }); }}
            hint={d.requireTotp && !settings.require_totp ? "On save, everyone without two-factor is signed out and must set it up at their next sign-in. You need it set up yourself first." : "Users can also be required one by one on the Users page."}
          />
        </FormSection>

        <FormSection title="Answer mode and test spend" description="How replies are produced, and how much the playground and test runs may spend each day.">
          <div className="grid cols-2">
            <SelectField label="Answer mode" value={d.answerMode} onChange={(v) => { setSaved(false); setD({ ...d, answerMode: v as Settings["answer_mode"] }); }} options={[{ value: "single_pass", label: "Single pass (one model call, cheapest)" }, { value: "two_pass", label: "Two pass (separate drafting step)" }]} />
            <TextField label="Daily test spend cap (USD)" inputMode="decimal" value={d.testCap} onChange={(v) => { setSaved(false); setD({ ...d, testCap: v }); }} error={errors.testCap} />
          </div>
        </FormSection>

        <FormSection title="Scoring and bans" description="Each bad message adds points to the sender's address. Points fade over the half-life; crossing a threshold warns, throttles, then bans.">
          <div className="grid cols-3">
            {POLICY_FIELDS.filter((f) => f.group === "score").map((f) => (
              <TextField key={f.key} label={f.label} inputMode="numeric" value={d.policy[f.key] ?? ""} onChange={(v) => setPolicy(f.key, v)} error={errors[f.key]} />
            ))}
            <TextField label="Ban length for repeat offences (hours)" hint="One value per offence, up to 6, separated by commas." value={d.escalation} onChange={(v) => { setSaved(false); setD({ ...d, escalation: v }); }} error={errors.escalation} />
          </div>
        </FormSection>

        <FormSection title="Who gets banned" description="A high score alone does not ban. Soft signals, such as off-topic questions, can only warn and slow a visitor down. A ban also needs hard evidence, such as a forged request header, or repeated medium signals, such as abusive messages.">
          <div className="grid cols-3">
            <SelectField label="Enforcement" value={d.enforcement} onChange={(v) => { setSaved(false); setD({ ...d, enforcement: v === "monitor" ? "monitor" : "enforce" }); }} options={ENFORCEMENT_OPTIONS} hint={d.enforcement === "monitor" ? "Nobody is banned. Would-be bans are written to the app log." : "Bans happen when a score and the evidence both call for one."} />
            {POLICY_FIELDS.filter((f) => f.group === "graded").map((f) => (
              <TextField key={f.key} label={f.label} inputMode={f.decimal ? "decimal" : "numeric"} value={d.policy[f.key] ?? ""} onChange={(v) => setPolicy(f.key, v)} error={errors[f.key]} hint={f.hint} />
            ))}
          </div>
        </FormSection>

        <FormSection title="Default limits for new bots" description="Starting values for new bots. Each bot can override them in its own settings.">
          <div className="grid cols-3">
            {LIMIT_FIELDS.map((k) => (
              <TextField key={k} label={LIMIT_LABELS[k]} inputMode="decimal" value={d.limits[k] ?? ""} onChange={(v) => { setSaved(false); setD({ ...d, limits: { ...d.limits, [k]: v } }); }} error={errors[`limits.${k}`]} />
            ))}
          </div>
        </FormSection>

        <FormSection title="Signing keys" description="Chat widget tickets and visitor sessions are signed with a key that rotates. After you rotate it, the old key keeps working for a short while so open chats are not cut off.">
          <div className="row">
            <ConfirmButton className="small" label="Rotate signing key now" confirmLabel="Confirm rotate" onConfirm={() => rotate.mutate()} />
            {rotate.data && <span className="hint" role="status">Rotated {Format.dateTime(rotate.data.rotated_at)}</span>}
          </div>
          <ErrorNote error={rotate.error} />
        </FormSection>
      </fieldset>
    </>
  );
}
