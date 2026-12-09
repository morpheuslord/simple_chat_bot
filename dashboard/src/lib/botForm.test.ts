import { describe, expect, it } from "vitest";
import type { Bot } from "../api/types";
import { BotForm } from "./botForm";

export const sampleBot: Bot = {
  id: "11111111-1111-1111-1111-111111111111",
  public_id: "b_abc",
  name: "Sales bot",
  enabled: true,
  allowed_origins: ["https://www.example.com", "https://*.example.org"],
  config: {
    persona: "friendly", purpose: "sell", instructions: "",
    restricted_topics: ["pricing"], restricted_patterns: ["secret\\d+"],
    look: {
      title: "Hi", logo_media_id: null, bubble_position: "bottom-right",
      colors: { accent: "#112233", background: "#ffffff", text: "#000000" },
      greeting: "Hello", placeholder: "Ask", privacy_notice: "We log chats", theme: "auto",
    },
    limits: { max_message_chars: 500, messages_per_session: 10, bot_messages_per_minute: 60, daily_spend_cap_usd: "2.00", history_turns: 4, max_output_tokens: 400, answer_timeout_s: 15 },
    sales: { cta_links: [{ label: "Demo", url: "https://example.com/demo" }], contact: "sales@example.com" },
    models: { answer: { provider_id: "p1", model_name: "gpt-x" }, judge: { provider_id: "p1", model_name: "gpt-mini" }, fallback: null },
    messages: { greeting: "Hello", refusal: "No", deflection: "Ask our team", not_in_knowledge: "Unknown", unavailable: "Down", pleasantry_replies: { hello: "Hi!" } },
    score_weights: { off_topic: 2 },
    extra_injection_patterns: [],
  },
};

describe("BotForm", () => {
  it("round-trips a valid bot", () => {
    const draft = BotForm.fromBot(sampleBot);
    expect(BotForm.validate(draft)).toEqual({});
    const patch = BotForm.toPatch(draft);
    expect(patch.config.limits?.daily_spend_cap_usd).toBe("2.00");
    expect(patch.config.models?.answer).toEqual({ provider_id: "p1", model_name: "gpt-x" });
    expect(patch.config.messages?.pleasantry_replies).toEqual({ hello: "Hi!" });
    expect(patch.allowed_origins).toHaveLength(2);
  });

  it("rejects an empty name and a huge one", () => {
    const d = BotForm.fromBot(sampleBot);
    d.name = "   ";
    expect(BotForm.validate(d).name).toBeDefined();
    d.name = "x".repeat(101);
    expect(BotForm.validate(d).name).toBeDefined();
  });

  it.each(["http://example.com", "example.com", "https://", "https://exa mple.com", "javascript:alert(1)", "https://a.com/path", "https://*", "https://" + "a".repeat(300) + ".com"])(
    "rejects origin %s",
    (origin) => {
      const d = BotForm.fromBot(sampleBot);
      d.allowedOrigins = origin;
      expect(BotForm.validate(d).allowedOrigins).toBeDefined();
    },
  );

  it("accepts origins with ports and wildcards", () => {
    const d = BotForm.fromBot(sampleBot);
    d.allowedOrigins = "https://app.example.com:8443\nhttps://*.example.com";
    expect(BotForm.validate(d).allowedOrigins).toBeUndefined();
  });

  it("rejects too many origins, too long instructions and bad patterns", () => {
    const d = BotForm.fromBot(sampleBot);
    d.allowedOrigins = Array.from({ length: 101 }, (_, i) => `https://a${i}.example.com`).join("\n");
    d.instructions = "x".repeat(8001);
    d.restrictedPatterns = "([unclosed";
    const e = BotForm.validate(d);
    expect(e.allowedOrigins).toBeDefined();
    expect(e.instructions).toBeDefined();
    expect(e.restrictedPatterns).toBeDefined();
  });

  it.each(["", "abc", "-1", "1.5", "0", "999999999"])("rejects message length %s", (v) => {
    const d = BotForm.fromBot(sampleBot);
    d.limits.max_message_chars = v;
    expect(BotForm.validate(d)["limits.max_message_chars"]).toBeDefined();
  });

  it.each(["0", "-2", "abc", "", "1e3", "1.1234567"])("rejects spend cap %s", (v) => {
    const d = BotForm.fromBot(sampleBot);
    d.limits.daily_spend_cap_usd = v;
    expect(BotForm.validate(d)["limits.daily_spend_cap_usd"]).toBeDefined();
  });

  it("rejects bad colors and links", () => {
    const d = BotForm.fromBot(sampleBot);
    d.look.colors.accent = "red";
    d.ctaLinks = [{ label: "", url: "javascript:alert(1)" }];
    const e = BotForm.validate(d);
    expect(e["color.accent"]).toBeDefined();
    expect(e["cta.0.label"]).toBeDefined();
    expect(e["cta.0.url"]).toBeDefined();
  });

  it("requires answer and judge models together", () => {
    const d = BotForm.fromBot(sampleBot);
    d.models.judge = "";
    expect(BotForm.validate(d).models).toBeDefined();
    d.models.answer = "";
    expect(BotForm.validate(d).models).toBeUndefined();
    expect(BotForm.toPatch(d).config.models).toBeNull();
  });

  it("rejects duplicate pleasantry names and bad weights", () => {
    const d = BotForm.fromBot(sampleBot);
    d.messages.pleasantry = [{ key: "hi", text: "a" }, { key: "hi", text: "b" }];
    d.scoreWeights = [{ key: "off_topic", value: "-3" }];
    const e = BotForm.validate(d);
    expect(e.pleasantry).toBeDefined();
    expect(e["weight.0.value"]).toBeDefined();
  });

  it("decodes model values safely", () => {
    expect(BotForm.decodeModel("")).toBeNull();
    expect(BotForm.decodeModel("::x")).toBeNull();
    expect(BotForm.decodeModel("p::")).toBeNull();
    expect(BotForm.decodeModel("p::a::b")).toEqual({ provider_id: "p", model_name: "a::b" });
  });
});
