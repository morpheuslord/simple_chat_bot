import { describe, expect, it, vi } from "vitest";
import { ChatApi } from "../src/widget/ChatApi";
import { ApiError } from "../src/widget/types";
import { jsonResponse } from "./support";

function api(response: Response | Error) {
  const fn = vi.fn(async () => {
    if (response instanceof Error) throw response;
    return response;
  });
  return { client: new ChatApi("", fn as unknown as typeof fetch), fn };
}

async function failure(p: Promise<unknown>): Promise<ApiError> {
  try {
    await p;
  } catch (e) {
    return e as ApiError;
  }
  throw new Error("expected failure");
}

describe("ChatApi requests", () => {
  it("sends bearer, seq and json body without credentials", async () => {
    const { client, fn } = api(jsonResponse({ reply: "hi", label: "answered", images: [], messages_left: 3, notice: null }));
    const out = await client.chat("KEY", 4, "hello");
    expect(out.reply).toBe("hi");
    const [url, init] = fn.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/v1/chat");
    expect(init.headers).toMatchObject({ Authorization: "Bearer KEY", "X-Seq": "4", "Content-Type": "application/json" });
    expect(init.body).toBe('{"message":"hello"}');
    expect(init.credentials).toBe("omit");
  });

  it("posts challenge and verify bodies", async () => {
    const c = api(jsonResponse({ challenge_id: "c", nonce: "n", action: "chat" }));
    expect(await c.client.challenge("T")).toEqual({ challenge_id: "c", nonce: "n", action: "chat" });
    expect((c.fn.mock.calls[0] as unknown as [string, RequestInit])[1].body).toBe('{"ticket":"T"}');
    const v = api(jsonResponse({ session_key: "k", expires_in: 600, messages_left: 10 }));
    expect(await v.client.verify("c", "tok")).toEqual({ session_key: "k", expires_in: 600, messages_left: 10 });
    expect((v.fn.mock.calls[0] as unknown as [string, RequestInit])[1].body).toBe('{"challenge_id":"c","turnstile_token":"tok"}');
  });
});

describe("ChatApi errors", () => {
  it.each([
    ["reverify", 401],
    ["slow_down", 429],
    ["blocked", 403],
    ["unavailable", 503],
    ["bad_request", 400],
  ] as const)("maps %s", async (code, status) => {
    const { client } = api(jsonResponse({ error: code, request_id: "r" }, status));
    const err = await failure(client.chat("k", 1, "x"));
    expect(err).toBeInstanceOf(ApiError);
    expect(err.code).toBe(code);
    expect(err.status).toBe(status);
  });

  it("reads Retry-After and ignores bad values", async () => {
    let err = await failure(api(jsonResponse({ error: "slow_down" }, 429, { "Retry-After": "12" })).client.chat("k", 1, "x"));
    expect(err.retryAfter).toBe(12);
    err = await failure(api(jsonResponse({ error: "slow_down" }, 429, { "Retry-After": "soon" })).client.chat("k", 1, "x"));
    expect(err.retryAfter).toBeNull();
    err = await failure(api(jsonResponse({ error: "slow_down" }, 429, { "Retry-After": "-5" })).client.chat("k", 1, "x"));
    expect(err.retryAfter).toBeNull();
  });

  it("falls back to the status when the body is not json or has an unknown code", async () => {
    expect((await failure(api(new Response("<html>", { status: 401 })).client.chat("k", 1, "x"))).code).toBe("reverify");
    expect((await failure(api(new Response("", { status: 429 })).client.chat("k", 1, "x"))).code).toBe("slow_down");
    expect((await failure(api(new Response("", { status: 403 })).client.chat("k", 1, "x"))).code).toBe("blocked");
    expect((await failure(api(jsonResponse({ error: "weird" }, 400)).client.chat("k", 1, "x"))).code).toBe("bad_request");
    expect((await failure(api(new Response("boom", { status: 500 })).client.chat("k", 1, "x"))).code).toBe("unavailable");
  });

  it("turns network failures into unavailable", async () => {
    const err = await failure(api(new TypeError("Failed to fetch")).client.chat("k", 1, "x"));
    expect(err.code).toBe("unavailable");
    expect(err.status).toBe(0);
  });

  it("rejects malformed success bodies", async () => {
    expect((await failure(api(jsonResponse({ nope: 1 })).client.chat("k", 1, "x"))).code).toBe("unavailable");
    expect((await failure(api(jsonResponse([1, 2])).client.chat("k", 1, "x"))).code).toBe("unavailable");
    expect((await failure(api(new Response("not json", { status: 200 })).client.chat("k", 1, "x"))).code).toBe("unavailable");
    expect((await failure(api(jsonResponse({ nonce: "n" })).client.challenge("t"))).code).toBe("unavailable");
    expect((await failure(api(jsonResponse({ session_key: "" })).client.verify("c", "t"))).code).toBe("unavailable");
  });

  it("cleans odd image lists and unknown notices", async () => {
    const body = {
      reply: "r",
      images: [{ url: "https://a/x.png", caption: 5 }, null, "x", { caption: "no url" }, { url: "/v1/media/1", caption: "ok" }],
      messages_left: "many",
      notice: "banana",
    };
    const out = await api(jsonResponse(body)).client.chat("k", 1, "x");
    expect(out.images).toEqual([
      { url: "https://a/x.png", caption: null },
      { url: "/v1/media/1", caption: "ok" },
    ]);
    expect(out.messages_left).toBe(0);
    expect(out.notice).toBeNull();
  });

  it("copes with a very large reply", async () => {
    const out = await api(jsonResponse({ reply: "x".repeat(2_000_000) })).client.chat("k", 1, "x");
    expect(out.reply.length).toBe(2_000_000);
  });
});
