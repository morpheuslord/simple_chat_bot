import { beforeEach, describe, expect, it } from "vitest";
import { SessionManager } from "../src/widget/SessionManager";

const verified = { session_key: "K1", expires_in: 600, messages_left: 10 };
let now = 1_000_000;
const make = (bot = "b_1", storage: Storage | null = window.sessionStorage) => new SessionManager(bot, storage, () => now);

beforeEach(() => {
  window.sessionStorage.clear();
  now = 1_000_000;
});

describe("SessionManager session", () => {
  it("starts empty", () => {
    expect(make().current()).toBeNull();
  });

  it("increments seq from 1 and persists across instances", () => {
    const a = make();
    a.start(verified);
    expect(a.nextSeq()).toBe(1);
    expect(a.nextSeq()).toBe(2);
    const b = make();
    expect(b.current()?.session_key).toBe("K1");
    expect(b.nextSeq()).toBe(3);
  });

  it("restarts seq at 1 on a new session", () => {
    const a = make();
    a.start(verified);
    a.nextSeq();
    a.start({ ...verified, session_key: "K2" });
    expect(a.nextSeq()).toBe(1);
  });

  it("drops expired sessions", () => {
    const a = make();
    a.start(verified);
    now += 601_000;
    expect(a.current()).toBeNull();
    expect(make().current()).toBeNull();
  });

  it("drops sessions with zero or negative lifetime", () => {
    const a = make();
    a.start({ ...verified, expires_in: -10 });
    expect(a.current()).toBeNull();
  });

  it("keeps sessions per bot", () => {
    make("b_1").start(verified);
    expect(make("b_2").current()).toBeNull();
  });

  it("tracks messages left and never goes negative", () => {
    const a = make();
    a.start(verified);
    a.recordReply(-4);
    expect(make().current()?.messages_left).toBe(0);
  });

  it("each reply starts the idle window again", () => {
    const a = make();
    a.start(verified);
    now += 500_000;
    a.recordReply(9);
    now += 500_000;
    expect(a.current()?.expires_at).toBe(now + 100_000);
    expect(make().current()?.messages_left).toBe(9);
    now += 100_000;
    expect(a.current()).toBeNull();
  });

  it("a reply after the session lapsed does not bring it back", () => {
    const a = make();
    a.start(verified);
    now += 601_000;
    a.recordReply(5);
    expect(a.current()).toBeNull();
    expect(make().current()).toBeNull();
  });

  it("clear removes the stored session", () => {
    const a = make();
    a.start(verified);
    a.clear();
    expect(a.current()).toBeNull();
    expect(make().current()).toBeNull();
  });

  it("throws when asking for a seq without a session", () => {
    expect(() => make().nextSeq()).toThrow();
  });

  it.each([
    "{not json",
    "null",
    "42",
    '{"session_key":""}',
    '{"session_key":"k","seq":1.5,"expires_at":1,"idle_ms":1,"messages_left":1}',
    '{"session_key":"k","seq":1,"expires_at":9e15,"messages_left":1}',
    '{"session_key":"k","seq":1,"expires_at":9e15,"idle_ms":"600","messages_left":1}',
    '{"session_key":7}',
  ])(
    "discards corrupt storage %j",
    (raw) => {
      window.sessionStorage.setItem("scb:session:b_1", raw);
      expect(make().current()).toBeNull();
      expect(window.sessionStorage.getItem("scb:session:b_1")).toBeNull();
    },
  );

  it("still works in memory when storage throws or is missing", () => {
    const broken = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("denied");
      },
      removeItem: () => {
        throw new Error("denied");
      },
    } as unknown as Storage;
    for (const storage of [broken, null]) {
      const a = make("b_1", storage);
      a.start(verified);
      expect(a.nextSeq()).toBe(1);
      expect(a.nextSeq()).toBe(2);
      a.saveTranscript([{ role: "user", text: "x" }]);
      expect(a.loadTranscript()).toEqual([]);
      a.clear();
      expect(a.current()).toBeNull();
    }
  });
});

describe("SessionManager reconnect note", () => {
  it("is handed over once", () => {
    expect(make().markReconnect("hello")).toBe(true);
    const b = make();
    expect(b.takeReconnect()).toEqual({ pending: "hello" });
    expect(b.takeReconnect()).toBeNull();
  });

  it("works without a pending message and stays per bot", () => {
    make("b_1").markReconnect(null);
    expect(make("b_2").takeReconnect()).toBeNull();
    expect(make("b_1").takeReconnect()).toEqual({ pending: null });
  });

  it.each([
    ["{bad", null],
    ["null", null],
    ["7", null],
    ['{"pending":5}', { pending: null }],
    ['{"pending":""}', { pending: null }],
    ["{}", { pending: null }],
  ])("reads garbage %j safely", (raw, expected) => {
    window.sessionStorage.setItem("scb:reconnect:b_1", raw);
    expect(make().takeReconnect()).toEqual(expected);
    expect(window.sessionStorage.getItem("scb:reconnect:b_1")).toBeNull();
  });

  it("clips an oversized pending message", () => {
    window.sessionStorage.setItem("scb:reconnect:b_1", JSON.stringify({ pending: "x".repeat(10_000) }));
    expect(make().takeReconnect()?.pending?.length).toBe(4000);
  });

  it("reports failure when storage is missing or throws", () => {
    const broken = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("quota");
      },
      removeItem: () => undefined,
    } as unknown as Storage;
    expect(make("b_1", null).markReconnect("x")).toBe(false);
    expect(make("b_1", broken).markReconnect("x")).toBe(false);
    expect(make("b_1", broken).takeReconnect()).toBeNull();
  });
});

describe("SessionManager transcript", () => {
  it("round trips entries with images", () => {
    const a = make();
    const entries = [
      { role: "user" as const, text: "hi" },
      { role: "bot" as const, text: "yo", images: [{ url: "https://x/y.png", caption: null }] },
    ];
    a.saveTranscript(entries);
    expect(make().loadTranscript()).toEqual(entries);
  });

  it("keeps only the last 40 entries and clips long text", () => {
    const a = make();
    a.saveTranscript(Array.from({ length: 100 }, (_, i) => ({ role: "user" as const, text: `m${i}` })));
    const loaded = a.loadTranscript();
    expect(loaded).toHaveLength(40);
    expect(loaded[0]?.text).toBe("m60");
    a.saveTranscript([{ role: "bot", text: "z".repeat(50_000) }]);
    expect(a.loadTranscript()[0]?.text.length).toBe(4000);
  });

  it("filters tampered entries", () => {
    window.sessionStorage.setItem(
      "scb:log:b_1",
      JSON.stringify([
        { role: "user", text: "ok" },
        { role: "admin", text: "bad role" },
        { role: "bot", text: 5 },
        { role: "bot", text: "x", images: [{ url: 5 }] },
        "str",
        null,
      ]),
    );
    expect(make().loadTranscript()).toEqual([{ role: "user", text: "ok" }]);
  });

  it("survives garbage", () => {
    window.sessionStorage.setItem("scb:log:b_1", "{{{");
    expect(make().loadTranscript()).toEqual([]);
    window.sessionStorage.setItem("scb:log:b_1", '{"a":1}');
    expect(make().loadTranscript()).toEqual([]);
  });
});
