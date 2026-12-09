import type { CalculatorRequest, CalculatorSetupResult, ModelRef, StageTokens } from "../api/types";

export type MixKey = "answered" | "refused" | "pleasantry" | "blocked";
export const MIX_KEYS: MixKey[] = ["answered", "refused", "pleasantry", "blocked"];

export interface CalculatorForm {
  conversationsPerDay: string;
  messagesPerConversation: string;
  /** Outcome mix as percentages typed by the user. */
  mixPercent: Record<MixKey, string>;
  stageTokens: Record<"answer" | "judge", Record<keyof StageTokens, string>>;
  dailyCapUsd: string;
  setups: { label: string; answer: ModelRef | null; judge: ModelRef | null }[];
}

export type FormErrors = Record<string, string>;

/**
 * Turns the calculator form into an API request and checks it first.
 * Only validation and display math live here; pricing is done by the server.
 */
export class CalculatorModel {
  static readonly maxConversations = 1e7;
  static readonly maxMessages = 100;
  static readonly maxSetups = 6;

  static toNumber(text: string): number | null {
    if (text.trim() === "") return null;
    const n = Number(text);
    return Number.isFinite(n) ? n : null;
  }

  static mixTotal(mix: Record<MixKey, string>): number {
    return MIX_KEYS.reduce((sum, key) => sum + (CalculatorModel.toNumber(mix[key]) ?? 0), 0);
  }

  static validate(form: CalculatorForm): FormErrors {
    const errors: FormErrors = {};
    const conv = CalculatorModel.toNumber(form.conversationsPerDay);
    if (conv === null || conv < 0 || conv > CalculatorModel.maxConversations) errors.conversationsPerDay = "Enter 0 to 10,000,000.";
    const msgs = CalculatorModel.toNumber(form.messagesPerConversation);
    if (msgs === null || msgs < 1 || msgs > CalculatorModel.maxMessages || !Number.isInteger(msgs)) errors.messagesPerConversation = "Enter a whole number from 1 to 100.";
    for (const key of MIX_KEYS) {
      const v = CalculatorModel.toNumber(form.mixPercent[key]);
      if (v === null || v < 0 || v > 100) errors[`mix.${key}`] = "0 to 100.";
    }
    if (!errors["mix.answered"] && Math.abs(CalculatorModel.mixTotal(form.mixPercent) - 100) > 0.01) {
      errors.mix = `Outcome mix adds up to ${CalculatorModel.mixTotal(form.mixPercent).toFixed(1)}%, it must be 100%.`;
    }
    for (const stage of ["answer", "judge"] as const) {
      for (const [field, text] of Object.entries(form.stageTokens[stage])) {
        const v = CalculatorModel.toNumber(text);
        if (v === null || v < 0 || v > 10_000_000) errors[`tokens.${stage}.${field}`] = "Enter 0 to 10,000,000.";
      }
    }
    if (form.dailyCapUsd.trim() !== "") {
      const cap = CalculatorModel.toNumber(form.dailyCapUsd);
      if (cap === null || cap <= 0) errors.dailyCapUsd = "Enter an amount above 0, or leave empty.";
    }
    if (form.setups.length < 1 || form.setups.length > CalculatorModel.maxSetups) errors.setups = "Use 1 to 6 setups.";
    form.setups.forEach((s, i) => {
      if (!s.label.trim()) errors[`setup.${i}.label`] = "Name the setup.";
      if (!s.answer) errors[`setup.${i}.answer`] = "Pick an answer model.";
    });
    return errors;
  }

  static toRequest(form: CalculatorForm): CalculatorRequest {
    const n = (t: string) => CalculatorModel.toNumber(t) ?? 0;
    const tokens = (s: Record<keyof StageTokens, string>): StageTokens => ({
      input_tokens: n(s.input_tokens),
      output_tokens: n(s.output_tokens),
      cache_read_tokens: n(s.cache_read_tokens),
      model_requests: n(s.model_requests),
    });
    return {
      conversations_per_day: n(form.conversationsPerDay),
      messages_per_conversation: n(form.messagesPerConversation),
      outcome_mix: {
        answered: n(form.mixPercent.answered) / 100,
        refused: n(form.mixPercent.refused) / 100,
        pleasantry: n(form.mixPercent.pleasantry) / 100,
        blocked: n(form.mixPercent.blocked) / 100,
      },
      setups: form.setups.map((s) => ({ label: s.label.trim(), models: { answer: s.answer, judge: s.judge } })),
      stage_tokens: { answer: tokens(form.stageTokens.answer), judge: tokens(form.stageTokens.judge) },
      ...(form.dailyCapUsd.trim() ? { daily_cap_usd: form.dailyCapUsd.trim() } : {}),
    };
  }

  /** How much more or less a setup costs per month than the first ("current") one. */
  static deltaVsCurrent(current: CalculatorSetupResult | undefined, other: CalculatorSetupResult): number | null {
    if (!current || current === other) return null;
    const base = Number(current.cost_per_month_usd);
    const value = Number(other.cost_per_month_usd);
    if (!Number.isFinite(base) || !Number.isFinite(value) || base <= 0) return null;
    return (value - base) / base;
  }

  /** Whole conversations per day, or a label when the cap cannot be hit or is not set. */
  static capLabel(value: number | null): string {
    if (value === null) return "No cap set";
    if (!Number.isFinite(value)) return "Unlimited";
    return Math.floor(value).toLocaleString("en-US");
  }
}
