import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { Settings } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { ReadOnlyNote } from "../components/access";
import { Badge, Banner, ConfirmButton, ErrorNote, FormSection, Loading, PageHead, SelectField, TextField, Toggle } from "../components/ui";
import { Format } from "../lib/format";
import "../styles/pages.css";

type Policy = Settings["gateway_policy"];
const POLICY_FIELDS: { key: Exclude<keyof Policy, "ban_escalation_hours">; label: string; min: number; max: number }[] = [
  { key: "score_half_life_minutes", label: "Score half-life (minutes)", min: 1, max: 100000 },
  { key: "warn_at", label: "Warn at score", min: 1, max: 100000 },
  { key: "throttle_at", label: "Throttle at score", min: 1, max: 100000 },
  { key: "ban_at", label: "Temporary ban at score", min: 1, max: 100000 },
  { key: "throttle_seconds", label: "Throttle: seconds between messages", min: 1, max: 3600 },
  { key: "permanent_flag_after", label: "Temporary bans before a permanent-ban review", min: 1, max: 100 },
  { key: "permanent_flag_window_days", label: "Counted over this many days", min: 1, max: 3650 },
];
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
      policy: Object.fromEntries(POLICY_FIELDS.map((f) => [f.key, String(s.gateway_policy[f.key])])),
      escalation: s.gateway_policy.ban_escalation_hours.join(", "),
      answerMode: s.answer_mode,
      testCap: s.test_spend_cap_usd,
      limits: Object.fromEntries(LIMIT_FIELDS.map((k) => [k, String(s.defaults.limits[k])])),
      requireTotp: s.require_totp,
    };
  }

  static parseEscalation(text: string): number[] | null {
    const parts = text.split(",").map((p) => p.trim()).filter(Boolean);
    if (parts.length < 1 || parts.length > 10) return null;
    const nums = parts.map(Number);
    return nums.every((n) => Number.isInteger(n) && n >= 1 && n <= 87600) ? nums : null;
  }

  static validate(d: SettingsDraft): Record<string, string> {
    const e: Record<string, string> = {};
    for (const f of POLICY_FIELDS) {
      const n = Number(d.policy[f.key]);
      if (d.policy[f.key]!.trim() === "" || !Number.isInteger(n) || n < f.min || n > f.max) e[f.key] = `Enter a whole number from ${f.min} to ${f.max}.`;
    }
    const w = Number(d.policy.warn_at), t = Number(d.policy.throttle_at), b = Number(d.policy.ban_at);
    if (!e.warn_at && !e.throttle_at && !(w < t)) e.throttle_at = "Set this above the warn score.";
    if (!e.throttle_at && !e.ban_at && !(t < b)) e.ban_at = "Set this above the throttle score.";
    if (!SettingsForm.parseEscalation(d.escalation)) e.escalation = "Enter hours separated by commas, such as 1, 24, 168.";
    if (!/^\d{1,6}(\.\d{1,6})?$/.test(d.testCap.trim())) e.testCap = "Enter an amount such as 1.00. Use 0 to turn test runs off.";
    for (const k of LIMIT_FIELDS) {
      const text = d.limits[k]!.trim();
      if (k === "daily_spend_cap_usd" ? !/^\d{1,6}(\.\d{1,6})?$/.test(text) || Number(text) <= 0 : !/^\d{1,7}$/.test(text) || Number(text) < 1) e[`limits.${k}`] = "Enter a number above 0.";
    }
    return e;
  }

  static toPatch(d: SettingsDraft, current: Settings) {
    return {
      gateway_policy: {
        ...current.gateway_policy,
        ...Object.fromEntries(POLICY_FIELDS.map((f) => [f.key, Number(d.policy[f.key])])),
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
            {POLICY_FIELDS.map((f) => (
              <TextField key={f.key} label={f.label} inputMode="numeric" value={d.policy[f.key] ?? ""} onChange={(v) => setPolicy(f.key, v)} error={errors[f.key]} />
            ))}
            <TextField label="Ban length for repeat offences (hours)" hint="One value per offence, separated by commas." value={d.escalation} onChange={(v) => { setSaved(false); setD({ ...d, escalation: v }); }} error={errors.escalation} />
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
