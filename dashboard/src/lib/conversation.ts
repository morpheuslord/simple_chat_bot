import type { Message, TestCaseInput } from "../api/types";
import { Format } from "./format";

/** Checks and converts the short conversations used by the playground and test sets. */
export class Conversation {
  static readonly maxMessages = 12;
  static readonly maxChars = 2000;

  /** Error text, or null when the conversation can be sent. */
  static validate(messages: Message[]): string | null {
    if (messages.length === 0) return "Write a question first.";
    if (messages.length > Conversation.maxMessages) return "At most 12 messages.";
    if (messages[messages.length - 1]!.role !== "user") return "The last message must be from the user.";
    if (messages.some((m) => m.text.trim() === "")) return "Messages cannot be empty.";
    if (messages.some((m) => m.text.length > Conversation.maxChars)) return "A message is longer than 2000 characters.";
    return null;
  }

  /** Reads "user: text" / "assistant: text" lines. Lines without a prefix continue the previous message. */
  static parseHistory(text: string): Message[] {
    const out: Message[] = [];
    for (const line of text.split(/\r?\n/)) {
      const m = /^\s*(user|assistant)\s*:\s?(.*)$/i.exec(line);
      if (m) out.push({ role: m[1]!.toLowerCase() as Message["role"], text: m[2]! });
      else if (out.length > 0 && line.trim() !== "") out[out.length - 1]!.text += `\n${line}`;
    }
    return out.map((x) => ({ ...x, text: x.text.trim() }));
  }

  static formatHistory(messages: Message[]): string {
    return messages.map((m) => `${m.role}: ${m.text}`).join("\n");
  }

  static validateCase(c: { question: string; historyText: string; mustMention: string; mustNotMention: string }): Record<string, string> {
    const errors: Record<string, string> = {};
    if (!c.question.trim()) errors.question = "Enter the question.";
    else if (c.question.length > Conversation.maxChars) errors.question = "At most 2000 characters.";
    const history = Conversation.parseHistory(c.historyText);
    if (history.length > Conversation.maxMessages - 1) errors.history = "At most 11 earlier messages.";
    else if (history.some((m) => !m.text || m.text.length > Conversation.maxChars)) errors.history = "Every earlier message needs text of up to 2000 characters.";
    if (c.historyText.trim() && history.length === 0) errors.history = 'Start each line with "user:" or "assistant:".';
    const must = Format.lines(c.mustMention);
    const mustNot = Format.lines(c.mustNotMention);
    if (must.length > 20 || mustNot.length > 20) errors.phrases = "At most 20 phrases in each list.";
    if (must.some((p) => p.length > 200) || mustNot.some((p) => p.length > 200)) errors.phrases = "Phrases are at most 200 characters.";
    const overlap = must.find((p) => mustNot.some((n) => n.toLowerCase() === p.toLowerCase()));
    if (overlap) errors.phrases = `"${Format.truncate(overlap, 30)}" is in both lists.`;
    return errors;
  }

  static toCaseInput(c: { question: string; historyText: string; expected: TestCaseInput["expected"]; mustMention: string; mustNotMention: string }): TestCaseInput {
    return {
      question: c.question.trim(),
      history: Conversation.parseHistory(c.historyText),
      expected: c.expected,
      must_mention: Format.lines(c.mustMention),
      must_not_mention: Format.lines(c.mustNotMention),
    };
  }
}
