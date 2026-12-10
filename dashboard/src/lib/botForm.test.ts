import { describe, expect, it } from "vitest";
import type { Bot, BotLook } from "../api/types";
import { sampleBot } from "../test/fixtures";
import { BOT_STEPS, BotForm, LOOK_LINES, LOOK_RANGES, type BotDraft } from "./botForm";

const draft = (): BotDraft => BotForm.fromBot(structuredClone(sampleBot));
const withLook = (change: (look: BotLook) => void): BotDraft => {
  const d = draft();
  change(d.look);
  return d;
};

describe("BotForm", () => {
  it("round-trips a valid bot", () => {
    const d = draft();
    expect(BotForm.validate(d)).toEqual({});
    const patch = BotForm.toPatch(d);
    expect(patch.config.limits?.daily_spend_cap_usd).toBe("2.00");
    expect(patch.config.models?.answer).toEqual({ provider_id: "p1", model_name: "gpt-x" });
    expect(patch.config.messages?.pleasantry_replies).toEqual({ hello: "Hi!" });
    expect(patch.allowed_origins).toHaveLength(2);
  });

  it("rejects an empty name and a huge one, counting characters like the server", () => {
    const d = draft();
    d.name = "   ";
    expect(BotForm.validate(d).name).toBeDefined();
    d.name = "x".repeat(121);
    expect(BotForm.validate(d).name).toBeDefined();
    d.name = "x".repeat(120);
    expect(BotForm.validate(d).name).toBeUndefined();
    // 120 emoji are 240 UTF-16 units but 120 characters.
    d.name = "😀".repeat(120);
    expect(BotForm.validate(d).name).toBeUndefined();
  });

  it.each(["http://example.com", "example.com", "https://", "https://exa mple.com", "javascript:alert(1)", "https://a.com/path", "https://*", "https://" + "a".repeat(300) + ".com", "http://localhost.evil.com"])(
    "rejects origin %s",
    (origin) => {
      const d = draft();
      d.allowedOrigins = origin;
      expect(BotForm.validate(d).allowedOrigins).toBeDefined();
    },
  );

  it("accepts origins with ports, wildcards and local testing", () => {
    const d = draft();
    d.allowedOrigins = "https://app.example.com:8443\nhttps://*.example.com\nhttp://localhost:5173";
    expect(BotForm.validate(d).allowedOrigins).toBeUndefined();
  });

  it("caps origins at the server's 50", () => {
    const d = draft();
    d.allowedOrigins = Array.from({ length: 51 }, (_, i) => `https://a${i}.example.com`).join("\n");
    expect(BotForm.validate(d).allowedOrigins).toMatch(/50/);
    d.allowedOrigins = Array.from({ length: 50 }, (_, i) => `https://a${i}.example.com`).join("\n");
    expect(BotForm.validate(d).allowedOrigins).toBeUndefined();
  });

  it("rejects too long instructions, persona and bad patterns", () => {
    const d = draft();
    d.instructions = "x".repeat(8001);
    d.persona = "x".repeat(2001);
    d.purpose = "x".repeat(4001);
    d.restrictedPatterns = "([unclosed";
    const e = BotForm.validate(d);
    expect(e.instructions).toBeDefined();
    expect(e.persona).toBeDefined();
    expect(e.purpose).toBeDefined();
    expect(e.restrictedPatterns).toBeDefined();
  });

  it.each(["", "abc", "-1", "1.5", "0", "999999999"])("rejects message length %s", (v) => {
    const d = draft();
    d.limits.max_message_chars = v;
    expect(BotForm.validate(d)["limits.max_message_chars"]).toBeDefined();
  });

  it.each(["0", "-2", "abc", "", "1e3", "1.1234567"])("rejects spend cap %s", (v) => {
    const d = draft();
    d.limits.daily_spend_cap_usd = v;
    expect(BotForm.validate(d)["limits.daily_spend_cap_usd"]).toBeDefined();
  });

  it("rejects bad colours and call-to-action links like the server", () => {
    const d = draft();
    d.look.colors.accent = "red";
    d.ctaLinks = [
      { label: "", url: "javascript:alert(1)" },
      { label: "x".repeat(61), url: "http://plain.example.com" },
      { label: "Mail us", url: "mailto:sales@example.com" },
    ];
    const e = BotForm.validate(d);
    expect(e["look.colors.accent"]).toBeDefined();
    expect(e["cta.0.label"]).toBeDefined();
    expect(e["cta.0.url"]).toBeDefined();
    expect(e["cta.1.label"]).toBeDefined();
    expect(e["cta.1.url"]).toBeDefined();
    expect(e["cta.2.label"]).toBeUndefined();
    expect(e["cta.2.url"]).toBeUndefined();
  });

  it("caps call-to-action links at 10", () => {
    const d = draft();
    d.ctaLinks = Array.from({ length: 11 }, (_, i) => ({ label: `L${i}`, url: `https://example.com/${i}` }));
    expect(BotForm.validate(d).cta).toBeDefined();
    d.ctaLinks.pop();
    expect(BotForm.validate(d).cta).toBeUndefined();
  });

  it("requires answer and judge models together", () => {
    const d = draft();
    d.models.judge = "";
    expect(BotForm.validate(d).models).toBeDefined();
    d.models.answer = "";
    expect(BotForm.validate(d).models).toBeUndefined();
    expect(BotForm.toPatch(d).config.models).toBeNull();
  });

  it("rejects duplicate pleasantry names and bad weights", () => {
    const d = draft();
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

describe("BotForm look", () => {
  // Every numeric look field: min and max pass, one past either end fails, junk fails.
  const ranges = Object.entries(LOOK_RANGES).flatMap(([section, fields]) =>
    Object.entries(fields as Record<string, { min: number; max: number }>).map(([field, r]) => [section, field, r.min, r.max] as const),
  );

  it.each(ranges)("accepts %s.%s at both ends of %i..%i", (section, field, min, max) => {
    for (const v of [min, max]) {
      const d = withLook((l) => ((l as unknown as Record<string, Record<string, unknown>>)[section]![field] = v));
      expect(BotForm.validate(d)[`look.${section}.${field}`]).toBeUndefined();
    }
  });

  it.each(ranges)("rejects %s.%s just outside %i..%i, and junk", (section, field, min, max) => {
    for (const v of [min - 1, max + 1, Number.NaN, Number.POSITIVE_INFINITY, min + 0.5, "15", true, null, 1e308]) {
      const d = withLook((l) => ((l as unknown as Record<string, Record<string, unknown>>)[section]![field] = v));
      expect(BotForm.validate(d)[`look.${section}.${field}`], `value ${String(v)}`).toMatch(/Whole number/);
    }
  });

  const lines = Object.entries(LOOK_LINES).flatMap(([section, fields]) => Object.entries(fields as Record<string, number>).map(([field, max]) => [section, field, max] as const));

  it.each(lines)("checks the one-line %s.%s (max %i) like the server", (section, field, max) => {
    const set = (v: unknown) => withLook((l) => ((l as unknown as Record<string, Record<string, unknown>>)[section]![field] = v));
    const key = `look.${section}.${field}`;
    expect(BotForm.validate(set("x".repeat(max)))[key]).toBeUndefined();
    // Trimmed before the cap, as the server does.
    expect(BotForm.validate(set(`   ${"x".repeat(max)}   `))[key]).toBeUndefined();
    expect(BotForm.validate(set("x".repeat(max + 1)))[key]).toMatch(/At most/);
    expect(BotForm.validate(set("a\nb"))[key]).toMatch(/one line/);
    expect(BotForm.validate(set("a\tb"))[key]).toMatch(/one line/);
    expect(BotForm.validate(set("a\u0000b"))[key]).toMatch(/one line/);
    expect(BotForm.validate(set("a\u007fb"))[key]).toMatch(/one line/);
    expect(BotForm.validate(set(""))[key]).toBeUndefined();
    expect(BotForm.validate(set(42))[key]).toBeDefined();
    // Markup is just text here; the widget renders it as text.
    expect(BotForm.validate(set("<img src=x onerror=alert(1)>".slice(0, max)))[key]).toBeUndefined();
  });

  it("checks starter questions: up to four, each one non-empty line of at most 80", () => {
    const set = (qs: unknown[]) => BotForm.validate(withLook((l) => (l.starter_questions = qs as string[])));
    expect(set(["One?", "Two?", "Three?", "Four?"])).toEqual({});
    expect(set(["1", "2", "3", "4", "5"])["look.starter_questions"]).toMatch(/4/);
    expect(set(["   "])["look.starter_questions.0"]).toMatch(/Enter some text/);
    expect(set(["ok", "x".repeat(81)])["look.starter_questions.1"]).toMatch(/80/);
    expect(set(["line\nbreak"])["look.starter_questions.0"]).toMatch(/one line/);
    expect(set([null])["look.starter_questions.0"]).toBeDefined();
    expect(set(["x".repeat(80)])).toEqual({});
  });

  it("allows null for the three optional colours only", () => {
    const ok = withLook((l) => Object.assign(l.colors, { user_bubble: null, bot_bubble: "#abcdef", header_background: "#ABCDEF" }));
    expect(BotForm.validate(ok)).toEqual({});
    for (const bad of ["abcdef", "#abc", "#abcdeg", "#abcdef00", "", "  #abcdef", "rgb(0,0,0)"]) {
      const e = BotForm.validate(withLook((l) => (l.colors.user_bubble = bad)));
      expect(e["look.colors.user_bubble"], bad).toBeDefined();
    }
    const nullAccent = withLook((l) => ((l.colors as Record<string, unknown>).accent = null));
    expect(BotForm.validate(nullAccent)["look.colors.accent"]).toBeDefined();
  });

  it("rejects values outside every choice list", () => {
    const e = BotForm.validate(
      withLook((l) => {
        const x = l as unknown as Record<string, Record<string, unknown> | string>;
        x.theme = "neon";
        x.bubble_position = "top-left";
        (x.typography as Record<string, unknown>).font = "comic";
        (x.shape as Record<string, unknown>).shadow = "huge";
        (x.header as Record<string, unknown>).style = "wavy";
        (x.launcher as Record<string, unknown>).shape = "star";
        (x.launcher as Record<string, unknown>).icon = "<svg>";
        (x.header as Record<string, unknown>).show_avatar = "true";
      }),
    );
    for (const k of ["theme", "bubble_position", "typography.font", "shape.shadow", "header.style", "launcher.shape", "launcher.icon", "header.show_avatar"]) {
      expect(e[`look.${k}`], k).toBeDefined();
    }
  });

  it("checks look texts: title required, caps on placeholder, privacy notice and greeting", () => {
    const e = BotForm.validate(
      withLook((l) => {
        l.title = "  ";
        l.placeholder = "x".repeat(201);
        l.privacy_notice = "x".repeat(1001);
      }),
    );
    expect(e["look.title"]).toBeDefined();
    expect(e["look.placeholder"]).toBeDefined();
    expect(e["look.privacy_notice"]).toBeDefined();
    const d = draft();
    d.messages.greeting = "x".repeat(1001);
    expect(BotForm.validate(d)["messages.greeting"]).toBeDefined();
  });

  it("fills in a look saved before the new options existed, and drops unknown keys", () => {
    const old = { title: "Old", colors: { accent: "#000000", background: "#FFFFFF", text: "#111111", sparkle: "yes" }, shape: null, launcher: "junk", bonus: 1 };
    const look = BotForm.normalizeLook(old);
    expect(look.title).toBe("Old");
    expect(look.colors).toEqual({ accent: "#000000", background: "#FFFFFF", text: "#111111", user_bubble: null, bot_bubble: null, header_background: null });
    expect(look.shape).toEqual(BotForm.defaultLook().shape);
    expect(look.launcher).toEqual(BotForm.defaultLook().launcher);
    expect(look).not.toHaveProperty("bonus");
    expect(BotForm.normalizeLook(null)).toEqual(BotForm.defaultLook());
    expect(BotForm.normalizeLook([1, 2])).toEqual(BotForm.defaultLook());
    // A copy: changing it leaves the defaults alone.
    BotForm.defaultLook().colors.accent = "#FF0000";
    expect(BotForm.defaultLook().colors.accent).toBe("#2563EB");
  });

  it("always sends the whole look, with one-line texts trimmed", () => {
    const bot: Bot = structuredClone(sampleBot);
    // An older API answer without the new sections still produces a full look.
    (bot.config as unknown as { look: Partial<BotLook> }).look = { title: "T", colors: bot.config.look.colors, theme: "dark" };
    const d = BotForm.fromBot(bot);
    d.look.launcher.teaser = "  Hello there  ";
    d.look.header.subtitle = " Online ";
    d.look.starter_questions = ["  Why?  "];
    const look = BotForm.toPatch(d).config.look!;
    expect(Object.keys(look).sort()).toEqual(Object.keys(BotForm.defaultLook()).sort());
    expect(look.launcher).toEqual({ ...BotForm.defaultLook().launcher, teaser: "Hello there" });
    expect(look.header.subtitle).toBe("Online");
    expect(look.starter_questions).toEqual(["Why?"]);
    expect(look.theme).toBe("dark");
  });

  it("starts a new bot from the server defaults and sends only what changed on create", () => {
    const d = BotForm.blank();
    expect(d.name).toBe("");
    expect(d.enabled).toBe(true);
    expect(d.look).toEqual(BotForm.defaultLook());
    d.name = "  Shop  ";
    expect(BotForm.toCreate(d)).toEqual({ name: "Shop", allowed_origins: [], config: {} });
    d.look.launcher.size = 64;
    d.allowedOrigins = "https://shop.example.com";
    const body = BotForm.toCreate(d);
    expect(body.allowed_origins).toEqual(["https://shop.example.com"]);
    expect(Object.keys(body.config)).toEqual(["look"]);
    expect(body.config.look?.launcher.size).toBe(64);
    expect(body.config.look?.panel).toEqual(BotForm.defaultLook().panel);
  });
});

describe("BotForm steps and server errors", () => {
  it.each([
    ["body.name", "name", "identity"],
    ["body.allowed_origins.3", "allowedOrigins", "identity"],
    ["body.config.look.panel.width", "look.panel.width", "look"],
    ["body.config.look.colors.user_bubble", "look.colors.user_bubble", "look"],
    ["body.config.look.starter_questions.2", "look.starter_questions.2", "look"],
    ["body.config.messages.greeting", "messages.greeting", "look"],
    ["body.config.messages.refusal", "messages.refusal", "behaviour"],
    ["body.config.messages.pleasantry_replies.hello", "pleasantry", "behaviour"],
    ["body.config.restricted_patterns.0", "restrictedPatterns", "behaviour"],
    ["body.config.persona", "persona", "behaviour"],
    ["body.config.sales.cta_links.1.url", "cta.1.url", "sales"],
    ["body.config.sales.cta_links", "cta", "sales"],
    ["body.config.sales.contact", "contact", "sales"],
    ["body.config.limits.max_output_tokens", "limits.max_output_tokens", "models"],
    ["body.config.models.answer.model_name", "models", "models"],
    ["body.config.score_weights.x", "scoreWeights", "models"],
    ["body", "_form", "review"],
    ["body.config.mystery", "_form", "review"],
    ["", "_form", "review"],
  ])("maps %s to %s on the %s step", (path, key, step) => {
    const e = BotForm.fromApiErrors([{ path, message: "bad" }]);
    expect(e).toEqual({ [key]: "bad" });
    expect(BotForm.stepOf(key)).toBe(step);
  });

  it("joins several server messages for one field and survives junk entries", () => {
    const e = BotForm.fromApiErrors([
      { path: "body.name", message: "too short" },
      { path: "body.name", message: "bad" },
      { path: undefined as unknown as string, message: undefined as unknown as string },
    ]);
    expect(e.name).toBe("too short bad");
    expect(e._form).toBe("Not valid.");
  });

  it("names the steps that have errors", () => {
    expect([...BotForm.stepsWithErrors({ name: "x", "look.launcher.size": "y", "cta.0.url": "z" })].sort()).toEqual(["identity", "look", "sales"]);
    expect(BotForm.stepsWithErrors({}).size).toBe(0);
    expect(BOT_STEPS.map((s) => s.key)).toEqual(["identity", "behaviour", "look", "sales", "models", "review"]);
  });

  it("lists changes by step for the review", () => {
    const base = draft();
    const d = draft();
    expect(BotForm.isDirty(base, d)).toBe(false);
    d.look.launcher.size = 64;
    d.look.colors.bot_bubble = "#EEEEEE";
    d.messages.greeting = "Hey";
    d.contact = "help@example.com";
    d.name = "Renamed";
    const changes = BotForm.changes(base, d);
    expect(changes.map((c) => [c.key, c.step])).toEqual([
      ["name", "identity"],
      ["look.colors.bot_bubble", "look"],
      ["look.launcher.size", "look"],
      ["messages.greeting", "look"],
      ["contact", "sales"],
    ]);
    expect(changes.find((c) => c.key === "look.launcher.size")).toMatchObject({ label: "Launcher size", before: "56", after: "64" });
    expect(changes.find((c) => c.key === "look.colors.bot_bubble")).toMatchObject({ label: "Bot bubble", before: "null", after: "#EEEEEE" });
    expect(BotForm.isDirty(base, d)).toBe(true);
  });

  it("labels keys readably", () => {
    expect(BotForm.label("look.launcher.teaser_delay_s")).toBe("Launcher teaser delay");
    expect(BotForm.label("look.panel.offset_x")).toBe("Panel offset x");
    expect(BotForm.label("allowedOrigins")).toBe("Allowed origins");
    expect(BotForm.label("look.starter_questions.3")).toBe("Starter questions");
    expect(BotForm.label("limits.max_message_chars")).toBe("Max message chars");
  });
});

describe("BotForm diagrams switch", () => {
  it("defaults on for new bots and for bots saved before the switch existed", () => {
    expect(BotForm.blank().diagrams).toBe(true);
    const old = structuredClone(sampleBot);
    delete old.config.diagrams;
    expect(BotForm.fromBot(old).diagrams).toBe(true);
  });

  it("round-trips off and on through the patch and the create payloads", () => {
    const d = draft();
    d.diagrams = false;
    expect(BotForm.toPatch(d).config.diagrams).toBe(false);
    expect(BotForm.toCreate(d).config.diagrams).toBe(false);
    d.diagrams = true;
    expect(BotForm.toPatch(d).config.diagrams).toBe(true);
  });

  it("maps a server error on the switch to the behaviour step", () => {
    expect(BotForm.stepOf("diagrams")).toBe("behaviour");
    expect(BotForm.fromApiErrors([{ path: "body.config.diagrams", message: "Input should be a valid boolean" }]).diagrams).toBeDefined();
  });
});

describe("BotForm answer cache", () => {
  it("fills the server defaults for bots saved before the cache existed", () => {
    const bot = structuredClone(sampleBot) as Bot;
    delete bot.config.cache;
    expect(BotForm.fromBot(bot).cache).toEqual({ enabled: true, similarity_threshold: "0.95", ttl_hours: "168", max_entries: "500" });
    expect(BotForm.blank().cache.enabled).toBe(true);
  });

  it("sends the settings as numbers and keeps them out of a create payload when untouched", () => {
    const d = draft();
    d.cache = { enabled: false, similarity_threshold: "0.9", ttl_hours: "24", max_entries: "100" };
    expect(BotForm.validate(d)).toEqual({});
    expect(BotForm.toPatch(d).config.cache).toEqual({ enabled: false, similarity_threshold: 0.9, ttl_hours: 24, max_entries: 100 });
    const fresh = BotForm.blank();
    fresh.name = "New";
    expect(BotForm.toCreate(fresh).config.cache).toBeUndefined();
  });

  it.each([
    ["similarity_threshold", ["", "0.84", "1", "0.995", "abc", "NaN", "Infinity", "-0.9"], ["0.85", "0.99", " 0.95 "]],
    ["ttl_hours", ["", "0", "721", "1.5", "1e9", "-1"], ["1", "720"]],
    ["max_entries", ["", "9", "1001", "10.5", "lots"], ["10", "1000"]],
  ] as const)("checks %s against the server's bounds", (key, bad, good) => {
    for (const value of bad) {
      const d = draft();
      d.cache[key] = value;
      expect(BotForm.validate(d)[`cache.${key}`], value).toBeDefined();
    }
    for (const value of good) {
      const d = draft();
      d.cache[key] = value;
      expect(BotForm.validate(d)[`cache.${key}`], value).toBeUndefined();
    }
  });

  it("maps server errors to the models step and labels the change for review", () => {
    const e = BotForm.fromApiErrors([{ path: "body.config.cache.ttl_hours", message: "too big" }]);
    expect(e).toEqual({ "cache.ttl_hours": "too big" });
    expect(BotForm.stepOf("cache.ttl_hours")).toBe("models");
    const base = draft();
    const changed = { ...base, cache: { ...base.cache, enabled: false } };
    expect(BotForm.changes(base, changed)).toEqual([expect.objectContaining({ key: "cache.enabled", step: "models", label: "Answer cache" })]);
  });
});
