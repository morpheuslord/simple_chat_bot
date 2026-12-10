import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type SyntheticEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ApiError } from "../../api/client";
import type { Bot } from "../../api/types";
import { useApi, useAuth } from "../../app/context";
import { ReadOnlyNote } from "../../components/access";
import { Banner, ErrorNote, PageHead, SidePanelLayout, Stepper, type Step } from "../../components/ui";
import { WidgetPreview } from "../../components/WidgetPreview";
import { BOT_STEPS, BotForm, type BotDraft, type BotStepKey, type FormErrors } from "../../lib/botForm";
import type { PreviewContent, PreviewState, PreviewView } from "../../lib/widgetStage";
import { BehaviourStep, IdentityStep, LOOK_IMAGE_FIELD, LookStep, ModelsStep, ReviewStep, SalesStep, type LookImageKind, type LookImages } from "./steps";

export const LEAVE_MESSAGE = "You have unsaved changes to this bot. Leave without saving?";
// Steps that show the live preview beside the form.
const PREVIEW_STEPS: ReadonlySet<BotStepKey> = new Set(["look", "sales", "review"]);
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];
const PREVIEW_STATES: readonly PreviewState[] = ["launcher", "teaser", "open"];

/** The save failed our own checks; nothing was sent. */
class DraftInvalid extends Error {
  constructor(readonly errors: FormErrors) {
    super("Fix the highlighted fields first.");
  }
}

/**
 * Asks before the page is left with unsaved changes: on reload or tab close (the browser's own
 * prompt) and on in-app links, which are checked before the router sees the click.
 */
export function useLeaveGuard(active: boolean, message = LEAVE_MESSAGE) {
  useEffect(() => {
    if (!active) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    const onClick = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const link = e.target instanceof Element ? e.target.closest("a[href]") : null;
      if (!link || link.getAttribute("target") === "_blank" || link.hasAttribute("download")) return;
      const to = new URL(link.getAttribute("href") ?? "", window.location.href);
      if (to.origin !== window.location.origin || to.pathname === window.location.pathname) return;
      if (!window.confirm(message)) {
        e.preventDefault();
        e.stopPropagation();
      }
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    document.addEventListener("click", onClick, true);
    return () => {
      window.removeEventListener("beforeunload", onBeforeUnload);
      document.removeEventListener("click", onClick, true);
    };
  }, [active, message]);
}

/** The step in the URL (?step=look), or the first one when it is missing or unknown. */
function useStepParam(): [BotStepKey, (step: BotStepKey) => void] {
  const [params, setParams] = useSearchParams();
  const raw = params.get("step");
  const step = BOT_STEPS.find((s) => s.key === raw)?.key ?? "identity";
  const go = (next: BotStepKey) =>
    setParams(
      (p) => {
        const out = new URLSearchParams(p);
        out.set("step", next);
        return out;
      },
      { replace: true },
    );
  return [step, go];
}

/** Multi-step editor for an existing bot, or for a new one when `bot` is null. */
export function BotEditor({ bot }: { bot: Bot | null }) {
  const api = useApi();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const isNew = bot === null;
  const { can } = useAuth();
  // View-only accounts see every step and the preview, but nothing can be changed or saved.
  const readOnly = !can("bots", "edit");
  const canPickModels = can("providers", "view");
  const [base, setBase] = useState<BotDraft>(() => (bot ? BotForm.fromBot(bot) : BotForm.blank()));
  const [draft, setDraft] = useState<BotDraft>(base);
  const [attempted, setAttempted] = useState(false);
  const [serverErrors, setServerErrors] = useState<FormErrors>({});
  const [saved, setSaved] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [step, setStep] = useStepParam();
  const [visited, setVisited] = useState<ReadonlySet<BotStepKey>>(() => new Set(isNew ? [step] : BOT_STEPS.map((s) => s.key)));
  const [view, setView] = useState<PreviewView>({ state: "open", scheme: "auto", device: "desktop", chat: "empty" });
  const embed = useQuery({ queryKey: ["bot-embed", bot?.id], queryFn: () => api.botEmbed(bot!.id), enabled: !isNew });

  // On narrow screens the step strip scrolls sideways; keep the current step in sight.
  useEffect(() => {
    document.querySelector('.bot-editor .stepper [aria-current="step"]')?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [step]);

  const dirty = useMemo(() => BotForm.isDirty(base, draft), [base, draft]);
  useLeaveGuard(dirty && !readOnly);

  // Field checks run live for saved bots; a new bot only shows them after its first save attempt.
  const clientErrors = useMemo(() => (attempted || !isNew ? BotForm.validate(draft) : {}), [attempted, isNew, draft]);
  const errors = useMemo(() => ({ ...serverErrors, ...clientErrors }), [serverErrors, clientErrors]);
  const errorSteps = BotForm.stepsWithErrors(errors);
  // A step counts as complete once seen and free of problems, whether or not they are shown yet.
  const openSteps = useMemo(() => BotForm.stepsWithErrors(BotForm.validate(draft)), [draft]);

  const update = (change: (d: BotDraft) => BotDraft) => {
    setSaved(false);
    setDraft(change);
  };
  const goTo = (next: BotStepKey) => {
    setVisited((v) => new Set(v).add(next));
    setStep(next);
  };

  const save = useMutation({
    mutationFn: async (): Promise<Bot> => {
      setAttempted(true);
      setServerErrors({});
      const e = BotForm.validate(draft);
      if (Object.keys(e).length > 0) throw new DraftInvalid(e);
      if (!bot) {
        const created = await api.createBot(BotForm.toCreate(draft));
        // A new bot starts enabled; turn it off afterwards if that was asked for.
        return draft.enabled === created.enabled ? created : api.updateBot(created.id, { enabled: draft.enabled });
      }
      return api.updateBot(bot.id, BotForm.toPatch(draft));
    },
    onSuccess: (result) => {
      void qc.invalidateQueries({ queryKey: ["bots"] });
      qc.setQueryData(["bot", result.id], result);
      if (isNew) {
        // Saved now, so nothing is lost by moving to the bot's own page.
        setBase(draft);
        navigate(`/bots/${result.id}?step=${step}`, { replace: true });
        return;
      }
      void qc.invalidateQueries({ queryKey: ["bot-embed", result.id] });
      const fresh = BotForm.fromBot(result);
      setBase(fresh);
      setDraft(fresh);
      setSaved(true);
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 422 && err.fields.length > 0) setServerErrors(BotForm.fromApiErrors(err.fields));
    },
  });

  // One upload flow for both look images; the kind decides which look field it fills.
  const upload = useMutation({
    mutationFn: async ({ kind, file }: { kind: LookImageKind; file: File }) => {
      if (!bot) throw new Error("Save the bot before adding images.");
      if (!IMAGE_TYPES.includes(file.type)) throw new Error("Use a PNG, JPEG or WEBP image.");
      if (file.size > 1024 * 1024) throw new Error("The image must be 1 MB or smaller.");
      return { kind, res: await api.uploadBotMedia(bot.id, kind, file) };
    },
    onSuccess: ({ kind, res }) => {
      setUploadError(null);
      update((d) => ({ ...d, look: { ...d.look, [LOOK_IMAGE_FIELD[kind]]: res.media_id } }));
    },
    onError: (e) => setUploadError(e instanceof Error ? e.message : "Upload failed."),
  });

  const imageUrl = (kind: LookImageKind) => {
    const id = draft.look[LOOK_IMAGE_FIELD[kind]];
    return id ? api.mediaUrl(id) : null;
  };
  const images: LookImages = {
    url: imageUrl,
    upload: (kind, file) => upload.mutate({ kind, file }),
    uploading: upload.isPending ? (upload.variables?.kind ?? null) : null,
    error: uploadError,
    blocked: readOnly ? "View only." : isNew ? "Save the bot first, then add images." : null,
  };

  const { look, ctaLinks } = draft;
  const greeting = draft.messages.greeting;
  const maxChars = draft.limits.max_message_chars;
  const content: PreviewContent = useMemo(() => {
    const cta = ctaLinks.find((l) => l.label.trim() && l.url.trim().startsWith("https://"));
    return {
      look,
      greeting,
      logoUrl: look.logo_media_id ? api.mediaUrl(look.logo_media_id) : null,
      bubbleIconUrl: look.bubble_icon_media_id ? api.mediaUrl(look.bubble_icon_media_id) : null,
      cta: cta ? { label: cta.label.trim(), url: cta.url.trim() } : null,
      maxMessageChars: Number(maxChars),
    };
  }, [api, look, ctaLinks, greeting, maxChars]);

  // Focusing (or clicking) a field marked data-preview="state[:chat]" shows the preview state it affects.
  const followField = (e: SyntheticEvent) => {
    const target = e.target instanceof Element ? e.target.closest<HTMLElement>("[data-preview]") : null;
    const [hint = "", chatHint] = (target?.dataset.preview ?? "").split(":");
    const state = PREVIEW_STATES.find((s) => s === hint);
    if (!state) return;
    setView((v) => {
      const chat = chatHint === "empty" || chatHint === "sample" ? chatHint : v.chat;
      const next: PreviewView = { ...v, state, chat };
      return next.state === v.state && next.chat === v.chat ? v : next;
    });
  };

  const steps: Step[] = BOT_STEPS.map((s) => ({
    title: s.title,
    description: s.description,
    state: errorSteps.has(s.key) ? "error" : s.key !== "review" && visited.has(s.key) && !openSteps.has(s.key) ? "complete" : undefined,
  }));
  const index = BOT_STEPS.findIndex((s) => s.key === step);
  const prev = BOT_STEPS[index - 1];
  const next = BOT_STEPS[index + 1];
  const invalid = save.error instanceof DraftInvalid || (save.error instanceof ApiError && save.error.status === 422);
  const badSteps = BOT_STEPS.filter((s) => errorSteps.has(s.key));

  const props = { draft, errors, update, readOnly };
  const body =
    step === "identity" ? (
      <IdentityStep {...props} embed={embed.data ?? null} embedLoading={!isNew && embed.isPending} />
    ) : step === "behaviour" ? (
      <BehaviourStep {...props} />
    ) : step === "look" ? (
      <LookStep {...props} images={images} />
    ) : step === "sales" ? (
      <SalesStep {...props} />
    ) : step === "models" ? (
      <ModelsStep {...props} isNew={isNew} canPickModels={canPickModels} botId={bot?.id ?? null} />
    ) : (
      <ReviewStep base={base} draft={draft} errors={errors} onGoTo={goTo} isNew={isNew} />
    );

  return (
    <div className="bot-editor" onFocusCapture={followField} onClickCapture={followField}>
      <PageHead title={isNew ? "New bot" : bot.name} subtitle={isNew ? "Work through the steps in any order, then create the bot." : `Public id ${bot.public_id}`}>
        <Link to="/bots">All bots</Link>
      </PageHead>
      {readOnly && <ReadOnlyNote area="bots" />}
      {saved && <Banner tone="ok">Saved.</Banner>}
      {invalid && badSteps.length > 0 && (
        <Banner tone="bad">
          <strong>Not saved.</strong> Fix the fields marked in:{" "}
          {badSteps.map((s, i) => (
            <span key={s.key}>
              {i > 0 && ", "}
              <button type="button" className="link" onClick={() => goTo(s.key)}>
                {s.title}
              </button>
            </span>
          ))}
          .
        </Banner>
      )}
      {save.error && !invalid && <ErrorNote error={save.error} />}

      <Stepper steps={steps} current={index} onSelect={(i) => goTo(BOT_STEPS[i]!.key)} label="Bot settings steps" orientation="horizontal" />

      <div className="editor-body">
        {PREVIEW_STEPS.has(step) ? (
          <SidePanelLayout asideLabel="Live preview" aside={<WidgetPreview content={content} view={view} onViewChange={setView} />}>
            {body}
          </SidePanelLayout>
        ) : (
          body
        )}
      </div>

      <div className="editor-bar" role="region" aria-label="Save and step navigation">
        <span className="editor-status" role="status">
          {readOnly ? "View only" : save.isPending ? "Saving…" : dirty ? "Unsaved changes" : isNew ? "Not created yet" : "All changes saved"}
        </span>
        <div className="row">
          {prev && (
            <button type="button" onClick={() => goTo(prev.key)}>
              Back
            </button>
          )}
          {next && (
            <button type="button" onClick={() => goTo(next.key)}>
              Next: {next.title}
            </button>
          )}
          {!readOnly && (
            <button type="button" className="primary" onClick={() => save.mutate()} disabled={save.isPending || (!isNew && !dirty)}>
              {save.isPending ? "Saving…" : isNew ? "Create bot" : "Save changes"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
