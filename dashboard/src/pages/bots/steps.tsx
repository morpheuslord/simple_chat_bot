import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment } from "react";
import type { BotEmbed, BotLook } from "../../api/types";
import { useApi } from "../../app/context";
import { ModelPickerText } from "../../components/pickers";
import { AreaField, Banner, CopyButton, Empty, ErrorNote, FormSection, Loading, TextField, Toggle } from "../../components/ui";
import { BOT_STEPS, BotForm, CACHE_RANGES, LOOK_LINES, LOOK_RANGES, OPTIONAL_COLORS, type BotDraft, type BotStepKey, type FormErrors, type OptionalColor } from "../../lib/botForm";
import { Format } from "../../lib/format";
import { WidgetBridge } from "../../lib/widgetStage";
import { ChoiceField, ColorField, Editable, LineField, RangeField, RowList } from "./fields";

/** What every step gets from the editor. `update` applies a change to the draft; `readOnly` locks every control. */
export interface StepProps {
  draft: BotDraft;
  errors: FormErrors;
  update: (change: (d: BotDraft) => BotDraft) => void;
  readOnly: boolean;
}

export type LookImageKind = "logo" | "bubble_icon";
export const LOOK_IMAGE_FIELD = { logo: "logo_media_id", bubble_icon: "bubble_icon_media_id" } as const;

/** Upload state and actions for the two look images, owned by the editor. */
export interface LookImages {
  url: (kind: LookImageKind) => string | null;
  upload: (kind: LookImageKind, file: File) => void;
  uploading: LookImageKind | null;
  error: string | null;
  /** Why uploads are off (a bot that is not saved yet), or null when they work. */
  blocked: string | null;
}

const set = <K extends keyof BotDraft>(update: StepProps["update"], key: K, value: BotDraft[K]) => update((d) => ({ ...d, [key]: value }));

// ---- 1. Identity & embed ----

export function IdentityStep({ draft, errors, update, readOnly, embed, embedLoading }: StepProps & { embed: BotEmbed | null; embedLoading: boolean }) {
  return (
    <div className="sections">
      <Editable readOnly={readOnly}>
        <FormSection title="Identity" description="How the bot is named in this dashboard, and whether it answers at all.">
          <TextField label="Name" value={draft.name} onChange={(v) => set(update, "name", v)} error={errors.name} />
          <Toggle label="Enabled" checked={draft.enabled} onChange={(v) => set(update, "enabled", v)} hint="A disabled bot keeps its settings but the widget will not load." />
        </FormSection>
        <FormSection title="Where it runs" description="Pages on these origins may load the widget. Everything else is refused.">
          <AreaField
            label="Allowed origins (one per line)"
            value={draft.allowedOrigins}
            onChange={(v) => set(update, "allowedOrigins", v)}
            error={errors.allowedOrigins}
            hint="Origins only, never a path: https://example.com covers every page on it. www.example.com is a different origin, so list it too, or use https://*.example.com (subdomains) plus the bare domain. http://localhost works only on a non-production server. Up to 50."
          />
        </FormSection>
      </Editable>
      <FormSection
        title="Embed on your site"
        description={
          <>
            Paste the snippet on a page whose origin is allowed. The bubble sits on the side set under Look, unless the script tag carries{" "}
            <code>data-position</code>.
          </>
        }
      >
        {embedLoading ? (
          <Loading label="Loading snippet" />
        ) : embed ? (
          <>
            <pre aria-label="Loader snippet">{embed.loader_snippet}</pre>
            <div className="row">
              <CopyButton text={embed.loader_snippet} label="Copy snippet" />
              <CopyButton text={embed.iframe_snippet} label="Copy iframe" />
            </div>
          </>
        ) : (
          <Empty>Save the bot to get its embed snippet.</Empty>
        )}
      </FormSection>
    </div>
  );
}

// ---- 2. Persona & behaviour ----

const FIXED_MESSAGES = [
  ["refusal", "Refusal", "Sent when a question is off topic or not allowed."],
  ["deflection", "Deflection", "Sent for restricted topics; mention how to reach a person."],
  ["not_in_knowledge", "Not in knowledge", "Sent when the knowledge base has no answer."],
  ["unavailable", "Unavailable", "Sent when no model can answer right now."],
] as const;

export function BehaviourStep({ draft, errors, update, readOnly }: StepProps) {
  const messages = draft.messages;
  return (
    <Editable readOnly={readOnly}>
      <div className="sections">
        <FormSection title="Persona and purpose" description="Who the bot is and what it is for. This shapes every answer.">
          <AreaField label="Persona" value={draft.persona} onChange={(v) => set(update, "persona", v)} error={errors.persona} hint={`${BotForm.chars(draft.persona)} / 2000`} />
          <AreaField label="Purpose" value={draft.purpose} onChange={(v) => set(update, "purpose", v)} error={errors.purpose} hint={`${BotForm.chars(draft.purpose)} / 4000`} />
          <AreaField
            label="Extra instructions"
            value={draft.instructions}
            onChange={(v) => set(update, "instructions", v)}
            error={errors.instructions}
            rows={6}
            hint={`${BotForm.chars(draft.instructions)} / ${BotForm.maxInstructions}`}
          />
          <Toggle
            label="Diagrams in answers"
            checked={draft.diagrams}
            onChange={(v) => set(update, "diagrams", v)}
            hint="Lets the bot add a small flowchart or sequence diagram, built only from your knowledge, when a picture explains steps better than text. The chat draws it; off sends text only."
          />
        </FormSection>
        <FormSection title="Restricted topics" description="Questions that match are deflected instead of answered.">
          <AreaField label="Topics to deflect (one per line)" value={draft.restrictedTopics} onChange={(v) => set(update, "restrictedTopics", v)} error={errors.restrictedTopics} />
          <AreaField label="Keyword patterns (one per line, regular expressions)" value={draft.restrictedPatterns} onChange={(v) => set(update, "restrictedPatterns", v)} error={errors.restrictedPatterns} />
          <AreaField label="Extra injection patterns (one per line)" value={draft.extraInjectionPatterns} onChange={(v) => set(update, "extraInjectionPatterns", v)} error={errors.extraInjectionPatterns} />
        </FormSection>
        <FormSection title="Fixed messages" description="Replies sent word for word. The greeting is edited with the look, under Conversation.">
          {FIXED_MESSAGES.map(([key, label, hint]) => (
            <AreaField
              key={key}
              label={label}
              rows={2}
              hint={hint}
              value={messages[key]}
              error={errors[`messages.${key}`]}
              onChange={(v) => update((d) => ({ ...d, messages: { ...d.messages, [key]: v } }))}
            />
          ))}
          <h3>Pleasantry replies</h3>
          {errors.pleasantry && <div className="err">{errors.pleasantry}</div>}
          <RowList
            rows={messages.pleasantry}
            onChange={(r) => update((d) => ({ ...d, messages: { ...d.messages, pleasantry: r } }))}
            blank={{ key: "", text: "" }}
            addLabel="Add pleasantry"
            itemName="pleasantry"
            max={20}
            render={(row, setRow) => (
              <>
                <TextField label="Type (hello, thanks…)" value={row.key} onChange={(v) => setRow({ ...row, key: v })} />
                <TextField label="Reply" value={row.text} onChange={(v) => setRow({ ...row, text: v })} />
              </>
            )}
          />
        </FormSection>
      </div>
    </Editable>
  );
}

// ---- 3. Look ----

const LOOK_SECTIONS = [
  ["look-brand", "Brand & colours"],
  ["look-type", "Typography & shape"],
  ["look-header", "Header"],
  ["look-launcher", "Launcher"],
  ["look-panel", "Panel"],
  ["look-conversation", "Conversation"],
] as const;

const opts = <const V extends string>(pairs: readonly (readonly [V, string])[]) => pairs.map(([value, label]) => ({ value, label }));
const COLOR_LABELS: Record<OptionalColor, string> = { user_bubble: "Visitor bubble", bot_bubble: "Bot bubble", header_background: "Header background" };

/** The image upload for the logo or the bubble icon, with the current image and a way back to the default. */
function LookImageField({ kind, label, removeLabel, look, images, onClear }: { kind: LookImageKind; label: string; removeLabel: string; look: BotLook; images: LookImages; onClear: () => void }) {
  const url = images.url(kind);
  return (
    <div className="field look-image">
      <label className="lbl" htmlFor={`look-image-${kind}`}>
        {label}
      </label>
      <div className="row">
        {url && <img className="look-thumb" src={url} alt={`Current ${label.toLowerCase()}`} width={40} height={40} />}
        <input
          id={`look-image-${kind}`}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          disabled={!!images.blocked}
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) images.upload(kind, f);
            e.target.value = "";
          }}
        />
        {look[LOOK_IMAGE_FIELD[kind]] && (
          <button type="button" className="small" onClick={onClear}>
            {removeLabel}
          </button>
        )}
      </div>
      <span className="hint">{images.blocked ?? (images.uploading === kind ? "Uploading…" : "PNG, JPEG or WEBP, up to 1 MB.")}</span>
    </div>
  );
}

export function LookStep({ draft, errors, update, readOnly, images }: StepProps & { images: LookImages }) {
  const look = draft.look;
  const setLook = (change: Partial<BotLook>) => update((d) => ({ ...d, look: { ...d.look, ...change } }));
  const setPart = <S extends "colors" | "typography" | "shape" | "panel" | "header" | "launcher">(section: S, change: Partial<BotLook[S]>) =>
    update((d) => ({ ...d, look: { ...d.look, [section]: { ...d.look[section], ...change } } }));
  const err = (path: string) => errors[`look.${path}`];
  const derived = WidgetBridge.derivedColors(look, look.theme === "dark" ? "dark" : "light");
  const range = <S extends keyof typeof LOOK_RANGES>(section: S, field: keyof (typeof LOOK_RANGES)[S], label: string, unit = "px", hint?: string) => (
    <RangeField
      label={label}
      hint={hint}
      unit={unit}
      range={LOOK_RANGES[section][field] as { min: number; max: number }}
      value={(look[section] as Record<string, number>)[field as string]!}
      error={err(`${section}.${String(field)}`)}
      onChange={(v) => setPart(section, { [field]: v } as Partial<BotLook[S]>)}
    />
  );

  return (
    <div className="stack">
      <nav className="look-jump" aria-label="Look sections">
        {LOOK_SECTIONS.map(([id, title]) => (
          <button key={id} type="button" className="small ghost" onClick={() => document.getElementById(id)?.scrollIntoView?.({ behavior: "smooth", block: "start" })}>
            {title}
          </button>
        ))}
      </nav>
      <Editable readOnly={readOnly}>
        <div className="sections">
          <FormSection id="look-brand" title="Brand & colours" description="Your name, logo and colours. Text colours are adjusted where needed so they stay readable. Optional colours left on derived are worked out from the three above; the values shown are for the light scheme (dark when the theme is Dark).">
            <div className="stack" data-preview="open:sample">
              <TextField label="Title" value={look.title} onChange={(v) => setLook({ title: v })} error={err("title")} />
              <ChoiceField label="Theme" value={look.theme} options={opts([["auto", "Follow visitor"], ["light", "Light"], ["dark", "Dark"]])} onChange={(theme) => setLook({ theme })} error={err("theme")} />
              <LookImageField kind="logo" label="Logo" removeLabel="Remove logo" look={look} images={images} onClear={() => setLook({ logo_media_id: null })} />
              <div className="grid cols-3 color-grid">
                <ColorField label="Accent" value={look.colors.accent} error={err("colors.accent")} onChange={(v) => setPart("colors", { accent: v ?? "" })} />
                <ColorField label="Background" value={look.colors.background} error={err("colors.background")} onChange={(v) => setPart("colors", { background: v ?? "" })} />
                <ColorField label="Text" value={look.colors.text} error={err("colors.text")} onChange={(v) => setPart("colors", { text: v ?? "" })} />
                {OPTIONAL_COLORS.map((key) => (
                  <ColorField key={key} label={COLOR_LABELS[key]} value={look.colors[key]} derived={derived[key]} error={err(`colors.${key}`)} onChange={(v) => setPart("colors", { [key]: v })} />
                ))}
              </div>
            </div>
          </FormSection>

          <FormSection id="look-type" title="Typography & shape" description="Fonts are installed system fonts, so nothing is downloaded by visitors.">
            <div className="stack" data-preview="open:sample">
              <ChoiceField
                label="Font"
                value={look.typography.font}
                options={opts([["system", "System"], ["humanist", "Humanist"], ["geometric", "Geometric"], ["serif", "Serif"], ["mono", "Mono"], ["rounded", "Rounded"]])}
                onChange={(font) => setPart("typography", { font })}
                error={err("typography.font")}
              />
              {range("typography", "size", "Text size")}
              <div className="grid cols-2">
                {range("shape", "panel_radius", "Panel corners")}
                {range("shape", "bubble_radius", "Bubble corners")}
              </div>
              <ChoiceField label="Shadow" value={look.shape.shadow} options={opts([["none", "None"], ["soft", "Soft"], ["strong", "Strong"]])} onChange={(shadow) => setPart("shape", { shadow })} error={err("shape.shadow")} />
            </div>
          </FormSection>

          <FormSection id="look-header" title="Header" description="The bar at the top of the open chat.">
            <div className="stack" data-preview="open">
              <ChoiceField
                label="Header style"
                value={look.header.style}
                options={opts([["gradient", "Gradient"], ["solid", "Solid"], ["minimal", "Minimal"]])}
                onChange={(style) => setPart("header", { style })}
                error={err("header.style")}
                hint={look.header.style === "minimal" ? "Minimal uses the panel background; the header colour is ignored." : undefined}
              />
              <LineField label="Subtitle" max={LOOK_LINES.header.subtitle} value={look.header.subtitle} onChange={(subtitle) => setPart("header", { subtitle })} error={err("header.subtitle")} hint="Leave empty to hide the line." />
              <Toggle label="Show the avatar in the header" checked={look.header.show_avatar} onChange={(show_avatar) => setPart("header", { show_avatar })} hint="Avatars beside the bot's messages stay either way." />
            </div>
          </FormSection>

          <FormSection id="look-launcher" title="Launcher" description="The button visitors click to open the chat, and the teaser that can pop up beside it.">
            <div className="stack" data-preview="launcher">
              <ChoiceField label="Position" value={look.bubble_position} options={opts([["bottom-right", "Bottom right"], ["bottom-left", "Bottom left"]])} onChange={(bubble_position) => setLook({ bubble_position })} error={err("bubble_position")} />
              <ChoiceField label="Shape" value={look.launcher.shape} options={opts([["circle", "Circle"], ["rounded-square", "Rounded square"], ["pill", "Pill"]])} onChange={(shape) => setPart("launcher", { shape })} error={err("launcher.shape")} />
              {range("launcher", "size", "Launcher size")}
              <LineField
                label="Label"
                max={LOOK_LINES.launcher.label}
                value={look.launcher.label}
                onChange={(label) => setPart("launcher", { label })}
                error={err("launcher.label")}
                hint={look.launcher.shape === "pill" ? "Shown beside the icon." : "Shown on the pill shape only."}
              />
              <ChoiceField label="Icon" value={look.launcher.icon} options={opts([["chat", "Chat"], ["sparkle", "Sparkle"], ["help", "Help"], ["headset", "Headset"]])} onChange={(icon) => setPart("launcher", { icon })} error={err("launcher.icon")} hint={look.bubble_icon_media_id ? "Your uploaded bubble icon is used instead." : undefined} />
              <LookImageField kind="bubble_icon" label="Bubble icon" removeLabel="Use the built-in icon" look={look} images={images} onClear={() => setLook({ bubble_icon_media_id: null })} />
              <div className="grid cols-2">
                {range("panel", "offset_x", "Distance from the side")}
                {range("panel", "offset_y", "Distance from the bottom")}
              </div>
            </div>
            <div className="stack" data-preview="teaser">
              <LineField label="Teaser" max={LOOK_LINES.launcher.teaser} value={look.launcher.teaser} onChange={(teaser) => setPart("launcher", { teaser })} error={err("launcher.teaser")} hint="A short line that pops up above the closed launcher." />
              {range("launcher", "teaser_delay_s", "Teaser delay", "s", "0 to 120 seconds. 0 turns the teaser off.")}
            </div>
            {images.error && <span className="err">{images.error}</span>}
          </FormSection>

          <FormSection id="look-panel" title="Panel" description="The size of the open chat on desktop. It shrinks to fit small windows and fills the screen on phones.">
            <div className="grid cols-2" data-preview="open">
              {range("panel", "width", "Width")}
              {range("panel", "height", "Height")}
            </div>
          </FormSection>

          <FormSection id="look-conversation" title="Conversation" description="What a visitor sees before and while they chat.">
            <div className="stack" data-preview="open:empty">
              <AreaField
                label="Greeting"
                rows={2}
                value={draft.messages.greeting}
                error={errors["messages.greeting"]}
                hint="The first message in the chat. Leave empty for none."
                onChange={(v) => update((d) => ({ ...d, messages: { ...d.messages, greeting: v } }))}
              />
              <TextField label="Input placeholder" value={look.placeholder} onChange={(placeholder) => setLook({ placeholder })} error={err("placeholder")} />
              <AreaField label="Privacy notice" rows={2} value={look.privacy_notice} onChange={(privacy_notice) => setLook({ privacy_notice })} error={err("privacy_notice")} hint="Shown under the message box." />
              <h3>Starter questions</h3>
              <p className="hint">Up to four suggestions shown under the greeting until the visitor asks something. Clicking one sends it.</p>
              {err("starter_questions") && <div className="err">{err("starter_questions")}</div>}
              <RowList
                rows={look.starter_questions}
                onChange={(starter_questions) => setLook({ starter_questions })}
                blank=""
                max={BotForm.maxStarters}
                addLabel="Add question"
                itemName="question"
                render={(q, setQ, i) => <LineField label={`Question ${i + 1}`} max={80} value={q} onChange={setQ} error={err(`starter_questions.${i}`)} />}
              />
            </div>
            <div className="stack" data-preview="open:sample">
              <ChoiceField label="Message style" value={look.shape.message_style} options={opts([["bubbles", "Bubbles"], ["flat", "Flat"]])} onChange={(message_style) => setPart("shape", { message_style })} error={err("shape.message_style")} hint="Flat drops the background behind the bot's replies." />
              <ChoiceField label="Density" value={look.shape.density} options={opts([["comfortable", "Comfortable"], ["compact", "Compact"]])} onChange={(density) => setPart("shape", { density })} error={err("shape.density")} />
            </div>
          </FormSection>
        </div>
      </Editable>
    </div>
  );
}

// ---- 4. Sales ----

export function SalesStep({ draft, errors, update, readOnly }: StepProps) {
  return (
    <Editable readOnly={readOnly}>
      <div className="sections">
        <FormSection title="Calls to action" description="Links the bot may suggest, such as booking a demo. https:// links or mailto: addresses.">
          {errors.cta && <div className="err">{errors.cta}</div>}
          <div data-preview="open:sample">
            <RowList
              rows={draft.ctaLinks}
              onChange={(r) => set(update, "ctaLinks", r)}
              blank={{ label: "", url: "" }}
              addLabel="Add call-to-action link"
              itemName="link"
              max={BotForm.maxCtaLinks}
              render={(row, setRow, i) => (
                <>
                  <TextField label="Label" value={row.label} onChange={(v) => setRow({ ...row, label: v })} error={errors[`cta.${i}.label`]} />
                  <TextField label="Link" value={row.url} onChange={(v) => setRow({ ...row, url: v })} error={errors[`cta.${i}.url`]} placeholder="https://www.example.com/demo" />
                </>
              )}
            />
          </div>
        </FormSection>
        <FormSection title="Human contact" description="Where deflections send people who need a person.">
          <TextField label="Human contact used in deflections" value={draft.contact} onChange={(v) => set(update, "contact", v)} error={errors.contact} placeholder="sales@example.com" />
        </FormSection>
      </div>
    </Editable>
  );
}

// ---- 5. Models & limits ----

const LIMIT_FIELDS: [keyof BotDraft["limits"], string, string?][] = [
  ["max_message_chars", "Max message length", "Characters per visitor message."],
  ["messages_per_session", "Messages per session"],
  ["bot_messages_per_minute", "Bot messages per minute"],
  ["daily_spend_cap_usd", "Daily spend cap (USD)"],
  ["history_turns", "History turns kept"],
  ["max_output_tokens", "Max output tokens"],
  ["answer_timeout_s", "Answer timeout (seconds)"],
];

/** The saved bot's cache counts, and "Clear cache" for editors. */
export function CacheStatus({ botId, readOnly }: { botId: string; readOnly: boolean }) {
  const api = useApi();
  const qc = useQueryClient();
  const stats = useQuery({ queryKey: ["bot-cache", botId], queryFn: () => api.botCache(botId) });
  const clear = useMutation({
    mutationFn: () => api.clearBotCache(botId),
    onSuccess: (fresh) => qc.setQueryData(["bot-cache", botId], fresh),
  });
  if (stats.isLoading) return <Loading label="Loading cache figures" />;
  if (stats.error) return <ErrorNote error={stats.error} />;
  const s = stats.data!;
  return (
    <div className="row" data-testid="cache-status">
      <span className="muted">
        {Format.int(s.entries)} cached · {Format.int(s.hits)} hits · {Format.int(s.misses)} misses · hit rate {s.hit_rate === null ? "–" : Format.pct(s.hit_rate)}
        {s.last_cleared_at && ` · cleared ${Format.dateTime(s.last_cleared_at)}`}
      </span>
      {!readOnly && (
        <button type="button" className="small" disabled={clear.isPending} onClick={() => clear.mutate()}>
          {clear.isPending ? "Clearing…" : "Clear cache"}
        </button>
      )}
      {clear.error && <ErrorNote error={clear.error} />}
    </div>
  );
}

const CACHE_FIELDS: [keyof typeof CACHE_RANGES, string, string][] = [
  ["similarity_threshold", "Similarity threshold", "How alike a reworded question must be to reuse an answer (0.85 to 0.99)."],
  ["ttl_hours", "Lifetime (hours)", "1 to 720. Never longer than the install's log retention."],
  ["max_entries", "Max entries", "10 to 1000; the oldest are dropped first."],
];

export function ModelsStep({ draft, errors, update, readOnly, isNew, canPickModels, botId = null }: StepProps & { isNew: boolean; canPickModels: boolean; botId?: string | null }) {
  const setModel = (k: keyof BotDraft["models"], v: string) => update((d) => ({ ...d, models: { ...d.models, [k]: v } }));
  const setCache = (k: keyof BotDraft["cache"], v: string | boolean) => update((d) => ({ ...d, cache: { ...d.cache, [k]: v } }));
  return (
    <Editable readOnly={readOnly}>
      <div className="sections">
        <FormSection title="Models" description="Leave both empty to use the install default. Only models that run with thinking off work in single-pass mode.">
          {!canPickModels && <Banner tone="info">Picking models needs view access to Providers &amp; pricing. Ask an owner for it.</Banner>}
          {errors.models && <div className="err">{errors.models}</div>}
          <ModelPickerText label="Answer model" value={draft.models.answer} onChange={(v) => setModel("answer", v)} />
          <ModelPickerText label="Judge model" value={draft.models.judge} onChange={(v) => setModel("judge", v)} />
          <ModelPickerText label="Fallback model (optional)" optional value={draft.models.fallback} onChange={(v) => setModel("fallback", v)} />
        </FormSection>
        <FormSection title="Limits" description={isNew ? "Left as they are, a new bot takes the install's defaults from Settings." : "Per-visitor and per-bot quotas."}>
          <div className="grid cols-2">
            {LIMIT_FIELDS.map(([k, label, hint]) => (
              <TextField
                key={k}
                label={label}
                hint={hint}
                inputMode="decimal"
                value={draft.limits[k]}
                onChange={(v) => update((d) => ({ ...d, limits: { ...d.limits, [k]: v } }))}
                error={errors[`limits.${k}`]}
              />
            ))}
          </div>
        </FormSection>
        <FormSection title="Answer cache" description="A visitor's first question that repeats an earlier grounded answer is answered without calling the model. Changing knowledge or saving the bot starts a fresh cache.">
          <Toggle label="Answer repeated questions from the cache" checked={draft.cache.enabled} onChange={(v) => setCache("enabled", v)} />
          <div className="grid cols-2">
            {CACHE_FIELDS.map(([k, label, hint]) => (
              <TextField key={k} label={label} hint={hint} inputMode="decimal" value={draft.cache[k]} onChange={(v) => setCache(k, v)} error={errors[`cache.${k}`]} />
            ))}
          </div>
          {botId && <CacheStatus botId={botId} readOnly={readOnly} />}
        </FormSection>
        <FormSection title="Score weights" description="Points added per event. Ban thresholds are install-wide, see Settings.">
          {errors.scoreWeights && <div className="err">{errors.scoreWeights}</div>}
          <RowList
            rows={draft.scoreWeights}
            onChange={(r) => set(update, "scoreWeights", r)}
            blank={{ key: "", value: "0" }}
            addLabel="Add event weight"
            itemName="weight"
            render={(row, setRow, i) => (
              <>
                <TextField label="Event" value={row.key} onChange={(v) => setRow({ ...row, key: v })} error={errors[`weight.${i}.key`]} />
                <TextField label="Points" value={row.value} onChange={(v) => setRow({ ...row, value: v })} error={errors[`weight.${i}.value`]} inputMode="numeric" />
              </>
            )}
          />
        </FormSection>
      </div>
    </Editable>
  );
}

// ---- 6. Review & save ----

const shorten = (text: string) => (text === "" ? "(empty)" : Format.truncate(text.replace(/\s+/g, " "), 60));

export function ReviewStep({ base, draft, errors, onGoTo, isNew }: { base: BotDraft; draft: BotDraft; errors: FormErrors; onGoTo: (step: BotStepKey) => void; isNew: boolean }) {
  const changes = BotForm.changes(base, draft);
  const byStep = (key: BotStepKey) => Object.entries(errors).filter(([k]) => BotForm.stepOf(k) === key);
  const problems = BOT_STEPS.map((s) => ({ step: s, items: byStep(s.key) })).filter((p) => p.items.length > 0);
  return (
    <div className="sections">
      <FormSection title="Needs attention" description="Fix these before saving. Each one links to its step.">
        {problems.length === 0 ? (
          <Banner tone="ok">Nothing to fix.</Banner>
        ) : (
          <ul className="review-problems">
            {problems.map(({ step, items }) => (
              <li key={step.key}>
                <button type="button" className="link" onClick={() => onGoTo(step.key)}>
                  {step.title}
                </button>
                <ul>
                  {items.map(([key, message]) => (
                    <li key={key}>
                      <strong>{key === "_form" ? "Request" : BotForm.label(key)}</strong>: {message}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        )}
      </FormSection>
      <FormSection title={isNew ? "What the new bot gets" : "What changed"} description={isNew ? "Settings that differ from a default bot." : "Unsaved changes, compared with the saved bot."}>
        {changes.length === 0 ? (
          <Empty>{isNew ? "Everything is at its default so far." : "No unsaved changes."}</Empty>
        ) : (
          <dl className="kv review-changes">
            {changes.map((c) => (
              <Fragment key={c.key}>
                <dt>
                  <span className="hint">{BOT_STEPS.find((s) => s.key === c.step)?.title}</span> {c.label}
                </dt>
                <dd>
                  <span className="was">{shorten(c.before)}</span> <span aria-hidden="true">→</span>
                  <span className="sr-only">changed to</span> <span className="now">{shorten(c.after)}</span>
                </dd>
              </Fragment>
            ))}
          </dl>
        )}
      </FormSection>
    </div>
  );
}
