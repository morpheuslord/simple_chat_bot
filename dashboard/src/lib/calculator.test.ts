import { describe, expect, it } from "vitest";
import type { CalculatorSetupResult } from "../api/types";
import { CalculatorModel, type CalculatorForm } from "./calculator";
import { Format } from "./format";

const model = { provider_id: "p", model_name: "m" };
function form(over: Partial<CalculatorForm> = {}): CalculatorForm {
  return {
    conversationsPerDay: "100",
    messagesPerConversation: "5",
    mixPercent: { answered: "70", refused: "10", pleasantry: "10", blocked: "10" },
    stageTokens: {
      answer: { input_tokens: "2000", output_tokens: "300", cache_read_tokens: "0", model_requests: "1" },
      judge: { input_tokens: "500", output_tokens: "50", cache_read_tokens: "0", model_requests: "1" },
    },
    dailyCapUsd: "2",
    setups: [{ label: "Current", answer: model, judge: model }],
    ...over,
  };
}
const setup = (month: string): CalculatorSetupResult => ({
  label: "x", cost_per_message_usd: "0", cost_per_conversation_usd: "0", cost_per_day_usd: "0",
  cost_per_month_usd: month, per_stage: [], conversations_per_day_at_cap: null, unpriced: [],
});

describe("CalculatorModel", () => {
  it("accepts a valid form and converts percentages to fractions", () => {
    const f = form();
    expect(CalculatorModel.validate(f)).toEqual({});
    const req = CalculatorModel.toRequest(f);
    expect(req.outcome_mix).toEqual({ answered: 0.7, refused: 0.1, pleasantry: 0.1, blocked: 0.1 });
    expect(req.daily_cap_usd).toBe("2");
    expect(req.stage_tokens.answer.input_tokens).toBe(2000);
  });

  it("omits the cap when left empty", () => {
    expect(CalculatorModel.toRequest(form({ dailyCapUsd: " " }))).not.toHaveProperty("daily_cap_usd");
  });

  it("rejects an outcome mix that does not add up to 100", () => {
    const errors = CalculatorModel.validate(form({ mixPercent: { answered: "50", refused: "10", pleasantry: "10", blocked: "10" } }));
    expect(errors.mix).toMatch(/80\.0%/);
  });

  it.each([
    ["", "empty"],
    ["abc", "text"],
    ["-1", "negative"],
    ["1e12", "huge"],
    ["NaN", "NaN"],
    ["Infinity", "infinity"],
  ])("rejects conversations %s (%s)", (value) => {
    expect(CalculatorModel.validate(form({ conversationsPerDay: value })).conversationsPerDay).toBeDefined();
  });

  it("rejects fractional, zero and oversized message counts", () => {
    for (const v of ["0", "1.5", "101", ""]) {
      expect(CalculatorModel.validate(form({ messagesPerConversation: v })).messagesPerConversation).toBeDefined();
    }
  });

  it("rejects bad tokens, caps, and setups", () => {
    const f = form({ dailyCapUsd: "-3", setups: [] });
    f.stageTokens.judge.input_tokens = "-5";
    const errors = CalculatorModel.validate(f);
    expect(errors["tokens.judge.input_tokens"]).toBeDefined();
    expect(errors.dailyCapUsd).toBeDefined();
    expect(errors.setups).toBeDefined();
  });

  it("requires a label and answer model on each setup, and at most six", () => {
    const bad = form({ setups: [{ label: " ", answer: null, judge: null }] });
    const errors = CalculatorModel.validate(bad);
    expect(errors["setup.0.label"]).toBeDefined();
    expect(errors["setup.0.answer"]).toBeDefined();
    const many = form({ setups: Array.from({ length: 7 }, (_, i) => ({ label: `s${i}`, answer: model, judge: null })) });
    expect(CalculatorModel.validate(many).setups).toBeDefined();
  });

  it("computes the delta against the current setup", () => {
    const current = setup("10.00");
    expect(CalculatorModel.deltaVsCurrent(current, setup("15.00"))).toBeCloseTo(0.5);
    expect(CalculatorModel.deltaVsCurrent(current, setup("5.00"))).toBeCloseTo(-0.5);
    expect(CalculatorModel.deltaVsCurrent(current, current)).toBeNull();
    expect(CalculatorModel.deltaVsCurrent(setup("0"), setup("1"))).toBeNull();
    expect(CalculatorModel.deltaVsCurrent(undefined, setup("1"))).toBeNull();
  });

  it("labels the conversations-at-cap output", () => {
    expect(CalculatorModel.capLabel(null)).toBe("No cap set");
    expect(CalculatorModel.capLabel(1234.9)).toBe("1,234");
    expect(CalculatorModel.capLabel(Infinity)).toBe("Unlimited");
  });
});

describe("Format", () => {
  it("shows money with sensible precision", () => {
    expect(Format.usd("0")).toBe("$0.00");
    expect(Format.usd("12.3456")).toBe("$12.35");
    expect(Format.usd("0.001234")).toBe("$0.001234");
    expect(Format.usd("1234567.5")).toBe("$1,234,567.50");
  });
  it("answers a dash for junk", () => {
    for (const v of [null, undefined, "", "abc", NaN, Infinity]) expect(Format.usd(v as never)).toBe(Format.dash);
    expect(Format.int(null)).toBe(Format.dash);
    expect(Format.dateTime("not a date")).toBe(Format.dash);
    expect(Format.pct(undefined)).toBe(Format.dash);
  });
  it("formats latency, percent and lines", () => {
    expect(Format.ms(450)).toBe("450 ms");
    expect(Format.ms(2500)).toBe("2.50 s");
    expect(Format.pct(0.1234)).toBe("12.3%");
    expect(Format.lines(" a \r\n\n b\n")).toEqual(["a", "b"]);
    expect(Format.truncate("x".repeat(500), 10)).toHaveLength(11);
  });
});
