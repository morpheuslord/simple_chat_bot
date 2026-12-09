import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, Route, Routes, useNavigate, useParams } from "react-router-dom";
import type { Bot } from "../api/types";
import { useApi, useBots } from "../app/context";
import { ModelPickerText } from "../components/pickers";
import { Badge, Card, CheckField, CopyButton, ErrorNote, Loading, PageHead, SelectField, TextField, AreaField, Banner } from "../components/ui";
import { WidgetPreview } from "../components/WidgetPreview";
import { BotForm, type BotDraft } from "../lib/botForm";

export function BotsPage() {
  return (
    <Routes>
      <Route index element={<BotList />} />
      <Route path=":id" element={<BotEditorLoader />} />
    </Routes>
  );
}

function BotList() {
  const api = useApi();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { bots, isPending, error } = useBots();
  const [name, setName] = useState("");
  const [origin, setOrigin] = useState("");
  const originOk = origin === "" || BotForm.isOrigin(origin.trim());
  const create = useMutation({
    mutationFn: () => api.createBot({ name: name.trim(), allowed_origins: origin.trim() ? [origin.trim()] : [] }),
    onSuccess: async (bot) => {
      await qc.invalidateQueries({ queryKey: ["bots"] });
      navigate(`/bots/${bot.id}`);
    },
  });
  return (
    <>
      <PageHead title="Bots" subtitle="Each bot has its own persona, knowledge, look and limits." />
      <ErrorNote error={error} />
      {isPending && <Loading />}
      <Card>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Public id</th>
                <th>Status</th>
                <th>Origins</th>
              </tr>
            </thead>
            <tbody>
              {bots.map((b) => (
                <tr key={b.id}>
                  <td>
                    <Link to={`/bots/${b.id}`}>{b.name}</Link>
                  </td>
                  <td className="mono">{b.public_id}</td>
                  <td>{b.enabled ? <Badge tone="ok">enabled</Badge> : <Badge>disabled</Badge>}</td>
                  <td>{b.allowed_origins.length}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <Card title="New bot">
        <form
          className="row"
          style={{ alignItems: "flex-start" }}
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim() && originOk) create.mutate();
          }}
        >
          <TextField label="Name" value={name} onChange={setName} maxLength={100} />
          <TextField label="Allowed origin (optional)" value={origin} onChange={setOrigin} placeholder="https://www.example.com" error={originOk ? undefined : "Use an https origin."} />
          <button className="primary" type="submit" disabled={!name.trim() || !originOk || create.isPending} style={{ marginTop: 20 }}>
            Create
          </button>
        </form>
        <ErrorNote error={create.error} />
      </Card>
    </>
  );
}

function BotEditorLoader() {
  const { id = "" } = useParams();
  const api = useApi();
  const q = useQuery({ queryKey: ["bot", id], queryFn: () => api.bot(id) });
  if (q.isPending) return <Loading />;
  if (q.error || !q.data) return <ErrorNote error={q.error} />;
  return <BotEditor bot={q.data} />;
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <fieldset>
      <legend>{title}</legend>
      <div className="stack">{children}</div>
    </fieldset>
  );
}

/** Edits one list of text rows (links, pleasantries, weights). */
function RowList<T>({ rows, onChange, blank, render, addLabel }: { rows: T[]; onChange: (rows: T[]) => void; blank: T; render: (row: T, set: (r: T) => void, index: number) => React.ReactNode; addLabel: string }) {
  return (
    <div className="stack">
      {rows.map((row, i) => (
        <div key={i} className="row" style={{ alignItems: "flex-start" }}>
          {render(row, (r) => onChange(rows.map((x, j) => (j === i ? r : x))), i)}
          <button className="small" style={{ marginTop: 20 }} onClick={() => onChange(rows.filter((_, j) => j !== i))} aria-label={`Remove row ${i + 1}`}>
            Remove
          </button>
        </div>
      ))}
      <div>
        <button className="small" onClick={() => onChange([...rows, blank])}>
          {addLabel}
        </button>
      </div>
    </div>
  );
}

type LookImageKind = "logo" | "bubble_icon";
const LOOK_IMAGE_FIELD = { logo: "logo_media_id", bubble_icon: "bubble_icon_media_id" } as const;

export function BotEditor({ bot }: { bot: Bot }) {
  const api = useApi();
  const qc = useQueryClient();
  const [draft, setDraft] = useState<BotDraft>(() => BotForm.fromBot(bot));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const embed = useQuery({ queryKey: ["bot-embed", bot.id], queryFn: () => api.botEmbed(bot.id) });
  const patch = <K extends keyof BotDraft>(key: K, value: BotDraft[K]) => {
    setSaved(false);
    setDraft((d) => ({ ...d, [key]: value }));
  };
  const setLook = (look: Partial<BotDraft["look"]>) => patch("look", { ...draft.look, ...look });
  const setLimit = (k: keyof BotDraft["limits"], v: string) => patch("limits", { ...draft.limits, [k]: v });

  const save = useMutation({
    mutationFn: () => {
      const e = BotForm.validate(draft);
      setErrors(e);
      if (Object.keys(e).length > 0) throw new Error("Fix the highlighted fields first.");
      return api.updateBot(bot.id, BotForm.toPatch(draft));
    },
    onSuccess: (updated) => {
      qc.setQueryData(["bot", bot.id], updated);
      void qc.invalidateQueries({ queryKey: ["bots"] });
      void qc.invalidateQueries({ queryKey: ["bot-embed", bot.id] });
      setSaved(true);
    },
  });

  // One upload flow for both look images; the kind decides which look field it fills.
  const upload = useMutation({
    mutationFn: async ({ kind, file }: { kind: LookImageKind; file: File }) => {
      if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) throw new Error("Use a PNG, JPEG or WEBP image.");
      if (file.size > 1024 * 1024) throw new Error("The image must be 1 MB or smaller.");
      return { kind, res: await api.uploadBotMedia(bot.id, kind, file) };
    },
    onSuccess: ({ kind, res }) => {
      setUploadError(null);
      setLook({ [LOOK_IMAGE_FIELD[kind]]: res.media_id });
    },
    onError: (e) => setUploadError(e instanceof Error ? e.message : "Upload failed."),
  });

  const lim = (k: keyof BotDraft["limits"], label: string, hint?: string) => (
    <TextField key={k} label={label} hint={hint} inputMode="decimal" value={draft.limits[k]} onChange={(v) => setLimit(k, v)} error={errors[`limits.${k}`]} />
  );
  const lookImageUrl = (kind: LookImageKind) => {
    const id = draft.look[LOOK_IMAGE_FIELD[kind]];
    return id ? api.mediaUrl(id) : null;
  };
  const lookImageField = (kind: LookImageKind, label: string, removeLabel: string) => (
    <label className="field">
      <span className="lbl">{label} (PNG, JPEG or WEBP, up to 1 MB)</span>
      <input
        type="file"
        aria-label={label}
        accept="image/png,image/jpeg,image/webp"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) upload.mutate({ kind, file: f });
          e.target.value = "";
        }}
      />
      {upload.isPending && upload.variables?.kind === kind && <span className="hint">Uploading…</span>}
      {draft.look[LOOK_IMAGE_FIELD[kind]] && (
        <button className="small" style={{ alignSelf: "flex-start" }} onClick={() => setLook({ [LOOK_IMAGE_FIELD[kind]]: null })}>
          {removeLabel}
        </button>
      )}
    </label>
  );

  return (
    <>
      <PageHead title={bot.name} subtitle={`Public id ${bot.public_id}`}>
        <Link to="/bots">All bots</Link>
        <button className="primary" onClick={() => save.mutate()} disabled={save.isPending}>
          {save.isPending ? "Saving…" : "Save changes"}
        </button>
      </PageHead>
      {saved && <Banner tone="ok">Saved.</Banner>}
      {save.error && (save.error instanceof Error && !("status" in save.error) ? <Banner tone="bad">{save.error.message}</Banner> : <ErrorNote error={save.error} />)}

      <Card title="Embed on your site">
        <div className="hint">Paste this on a page whose origin is in the allowed list.</div>
        <pre aria-label="Loader snippet">{embed.data?.loader_snippet ?? "Loading…"}</pre>
        <div className="row" style={{ marginTop: 6 }}>
          {embed.data && <CopyButton text={embed.data.loader_snippet} label="Copy snippet" />}
          {embed.data && <CopyButton text={embed.data.iframe_snippet} label="Copy iframe" />}
        </div>
      </Card>

      <div className="grid cols-2" style={{ alignItems: "start" }}>
        <div>
          <Section title="Identity">
            <TextField label="Name" value={draft.name} onChange={(v) => patch("name", v)} error={errors.name} maxLength={120} />
            <CheckField label="Enabled" checked={draft.enabled} onChange={(v) => patch("enabled", v)} />
            <AreaField label="Allowed origins (one per line)" value={draft.allowedOrigins} onChange={(v) => patch("allowedOrigins", v)} error={errors.allowedOrigins} hint="Exact https origins, or https://*.example.com for subdomains." />
          </Section>

          <Section title="Persona and purpose">
            <AreaField label="Persona" value={draft.persona} onChange={(v) => patch("persona", v)} maxLength={4000} />
            <AreaField label="Purpose" value={draft.purpose} onChange={(v) => patch("purpose", v)} maxLength={4000} />
            <AreaField label="Extra instructions" value={draft.instructions} onChange={(v) => patch("instructions", v)} error={errors.instructions} rows={6} hint={`${draft.instructions.length} / ${BotForm.maxInstructions}`} />
          </Section>

          <Section title="Sales">
            <RowList
              rows={draft.ctaLinks}
              onChange={(r) => patch("ctaLinks", r)}
              blank={{ label: "", url: "" }}
              addLabel="Add call-to-action link"
              render={(row, set, i) => (
                <>
                  <TextField label="Label" value={row.label} onChange={(v) => set({ ...row, label: v })} error={errors[`cta.${i}.label`]} maxLength={80} />
                  <TextField label="Link" value={row.url} onChange={(v) => set({ ...row, url: v })} error={errors[`cta.${i}.url`]} maxLength={2000} />
                </>
              )}
            />
            <TextField label="Human contact used in deflections" value={draft.contact} onChange={(v) => patch("contact", v)} maxLength={200} />
          </Section>

          <Section title="Restricted topics">
            <AreaField label="Topics to deflect (one per line)" value={draft.restrictedTopics} onChange={(v) => patch("restrictedTopics", v)} error={errors.restrictedTopics} />
            <AreaField label="Keyword patterns (one per line, regular expressions)" value={draft.restrictedPatterns} onChange={(v) => patch("restrictedPatterns", v)} error={errors.restrictedPatterns} />
            <AreaField label="Extra injection patterns (one per line)" value={draft.extraInjectionPatterns} onChange={(v) => patch("extraInjectionPatterns", v)} error={errors.extraInjectionPatterns} />
          </Section>

          <Section title="Messages">
            {(["greeting", "refusal", "deflection", "not_in_knowledge", "unavailable"] as const).map((k) => (
              <AreaField key={k} label={k.replace(/_/g, " ")} rows={2} value={draft.messages[k]} onChange={(v) => patch("messages", { ...draft.messages, [k]: v })} maxLength={1000} />
            ))}
            <h3>Pleasantry replies</h3>
            {errors.pleasantry && <div className="err">{errors.pleasantry}</div>}
            <RowList
              rows={draft.messages.pleasantry}
              onChange={(r) => patch("messages", { ...draft.messages, pleasantry: r })}
              blank={{ key: "", text: "" }}
              addLabel="Add pleasantry"
              render={(row, set) => (
                <>
                  <TextField label="Type (hello, thanks…)" value={row.key} onChange={(v) => set({ ...row, key: v })} maxLength={40} />
                  <TextField label="Reply" value={row.text} onChange={(v) => set({ ...row, text: v })} maxLength={500} />
                </>
              )}
            />
          </Section>
        </div>

        <div>
          <Section title="Look">
            <TextField label="Title" value={draft.look.title} onChange={(v) => setLook({ title: v })} error={errors.title} maxLength={80} />
            <div className="row">
              {(["accent", "background", "text"] as const).map((k) => (
                <label key={k} className="field">
                  <span className="lbl">{k}</span>
                  <div className="row">
                    <input type="color" aria-label={`${k} colour picker`} value={BotForm.isColor(draft.look.colors[k]) ? draft.look.colors[k] : "#000000"} onChange={(e) => setLook({ colors: { ...draft.look.colors, [k]: e.target.value } })} />
                    <input style={{ width: 90 }} value={draft.look.colors[k]} aria-label={`${k} colour`} aria-invalid={!!errors[`color.${k}`]} onChange={(e) => setLook({ colors: { ...draft.look.colors, [k]: e.target.value } })} />
                  </div>
                  {errors[`color.${k}`] && <span className="err">{errors[`color.${k}`]}</span>}
                </label>
              ))}
            </div>
            <div className="grid cols-2">
              <SelectField label="Bubble position" value={draft.look.bubble_position} onChange={(v) => setLook({ bubble_position: v as BotDraft["look"]["bubble_position"] })} options={[{ value: "bottom-right", label: "Bottom right" }, { value: "bottom-left", label: "Bottom left" }]} />
              <SelectField label="Theme" value={draft.look.theme} onChange={(v) => setLook({ theme: v as BotDraft["look"]["theme"] })} options={[{ value: "auto", label: "Auto" }, { value: "light", label: "Light" }, { value: "dark", label: "Dark" }]} />
            </div>
            <TextField label="Greeting" value={draft.look.greeting} onChange={(v) => setLook({ greeting: v })} maxLength={500} />
            <TextField label="Input placeholder" value={draft.look.placeholder} onChange={(v) => setLook({ placeholder: v })} maxLength={120} />
            <AreaField label="Privacy notice" rows={2} value={draft.look.privacy_notice} onChange={(v) => setLook({ privacy_notice: v })} maxLength={500} />
            {lookImageField("logo", "Logo", "Remove logo")}
            {lookImageField("bubble_icon", "Bubble icon", "Use the default bubble icon")}
            {uploadError && <span className="err">{uploadError}</span>}
          </Section>

          <Card title="Live preview">
            <WidgetPreview look={draft.look} logoUrl={lookImageUrl("logo")} bubbleIconUrl={lookImageUrl("bubble_icon")} />
          </Card>

          <Section title="Limits">
            <div className="grid cols-2">
              {lim("max_message_chars", "Max message length")}
              {lim("messages_per_session", "Messages per session")}
              {lim("bot_messages_per_minute", "Bot messages per minute")}
              {lim("daily_spend_cap_usd", "Daily spend cap (USD)")}
              {lim("history_turns", "History turns kept")}
              {lim("max_output_tokens", "Max output tokens")}
              {lim("answer_timeout_s", "Answer timeout (seconds)")}
            </div>
          </Section>

          <Section title="Score weights">
            <div className="hint">Points added per event. Ban thresholds are install-wide, see Settings.</div>
            <RowList
              rows={draft.scoreWeights}
              onChange={(r) => patch("scoreWeights", r)}
              blank={{ key: "", value: "0" }}
              addLabel="Add event weight"
              render={(row, set, i) => (
                <>
                  <TextField label="Event" value={row.key} onChange={(v) => set({ ...row, key: v })} error={errors[`weight.${i}.key`]} maxLength={40} />
                  <TextField label="Points" value={row.value} onChange={(v) => set({ ...row, value: v })} error={errors[`weight.${i}.value`]} inputMode="numeric" />
                </>
              )}
            />
          </Section>

          <Section title="Models">
            {errors.models && <div className="err">{errors.models}</div>}
            <div className="hint">Leave both empty to use the install default. Only models that run with thinking off work in single-pass mode.</div>
            <ModelPickerText label="Answer model" value={draft.models.answer} onChange={(v) => patch("models", { ...draft.models, answer: v })} />
            <ModelPickerText label="Judge model" value={draft.models.judge} onChange={(v) => patch("models", { ...draft.models, judge: v })} />
            <ModelPickerText label="Fallback model (optional)" optional value={draft.models.fallback} onChange={(v) => patch("models", { ...draft.models, fallback: v })} />
          </Section>
        </div>
      </div>
      <div className="row end">
        <button className="primary" onClick={() => save.mutate()} disabled={save.isPending}>
          Save changes
        </button>
      </div>
    </>
  );
}
