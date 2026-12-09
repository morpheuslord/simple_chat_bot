import { describe, expect, it } from "vitest";
import { Conversation } from "./conversation";

describe("Conversation", () => {
  it("validates conversations", () => {
    expect(Conversation.validate([{ role: "user", text: "hi" }])).toBeNull();
    expect(Conversation.validate([])).toMatch(/question/);
    expect(Conversation.validate([{ role: "assistant", text: "hi" }])).toMatch(/last message/);
    expect(Conversation.validate([{ role: "user", text: "   " }])).toMatch(/empty/);
    expect(Conversation.validate([{ role: "user", text: "x".repeat(2001) }])).toMatch(/2000/);
    expect(Conversation.validate(Array.from({ length: 13 }, () => ({ role: "user" as const, text: "a" })))).toMatch(/12/);
  });

  it("parses and formats history, keeping multi-line messages", () => {
    const text = "user: hello\nassistant: hi there\nsecond line\nUSER: more";
    const parsed = Conversation.parseHistory(text);
    expect(parsed).toEqual([
      { role: "user", text: "hello" },
      { role: "assistant", text: "hi there\nsecond line" },
      { role: "user", text: "more" },
    ]);
    expect(Conversation.parseHistory(Conversation.formatHistory(parsed))).toEqual(parsed);
  });

  it("ignores stray text before the first prefix", () => {
    expect(Conversation.parseHistory("garbage\nuser: a")).toEqual([{ role: "user", text: "a" }]);
  });

  it("validates test cases for empty, huge and contradictory input", () => {
    const base = { question: "q", historyText: "", mustMention: "", mustNotMention: "" };
    expect(Conversation.validateCase(base)).toEqual({});
    expect(Conversation.validateCase({ ...base, question: " " }).question).toBeDefined();
    expect(Conversation.validateCase({ ...base, question: "x".repeat(2001) }).question).toBeDefined();
    expect(Conversation.validateCase({ ...base, historyText: "no prefix" }).history).toBeDefined();
    expect(Conversation.validateCase({ ...base, mustMention: "Refund", mustNotMention: "refund" }).phrases).toMatch(/both/);
    expect(Conversation.validateCase({ ...base, mustMention: Array.from({ length: 21 }, (_, i) => `p${i}`).join("\n") }).phrases).toBeDefined();
    expect(Conversation.validateCase({ ...base, mustNotMention: "x".repeat(201) }).phrases).toBeDefined();
  });

  it("builds a case input", () => {
    const c = Conversation.toCaseInput({ question: " q ", historyText: "user: a\nassistant: b", expected: "answered", mustMention: "x\n\ny", mustNotMention: "" });
    expect(c).toEqual({ question: "q", history: [{ role: "user", text: "a" }, { role: "assistant", text: "b" }], expected: "answered", must_mention: ["x", "y"], must_not_mention: [] });
  });
});
