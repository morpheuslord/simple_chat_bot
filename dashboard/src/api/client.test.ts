import { describe, expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "./client";

function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function setup(response: Response | (() => Response), extra: ConstructorParameters<typeof ApiClient>[0] = {}) {
  const fetchImpl = vi.fn(async (..._args: unknown[]) => (typeof response === "function" ? response() : response));
  const onUnauthorized = vi.fn();
  const client = new ApiClient({ fetchImpl: fetchImpl as unknown as typeof fetch, onUnauthorized, cookieSource: () => "", ...extra });
  return { client, fetchImpl, onUnauthorized };
}

function lastInit(fetchImpl: { mock: { calls: unknown[][] } }): RequestInit {
  return fetchImpl.mock.calls.at(-1)![1] as RequestInit;
}

describe("ApiClient", () => {
  it("sends cookies and no CSRF header on GET", async () => {
    const { client, fetchImpl } = setup(jsonResponse(200, { ok: 1 }));
    client.setCsrfToken("tok");
    await expect(client.get("/bots")).resolves.toEqual({ ok: 1 });
    const init = lastInit(fetchImpl);
    expect(init.credentials).toBe("same-origin");
    expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBeUndefined();
    expect(fetchImpl.mock.calls[0]![0]).toBe("/api/v1/bots");
  });

  it.each(["POST", "PUT", "PATCH", "DELETE"])("adds the CSRF header on %s", async (method) => {
    const { client, fetchImpl } = setup(jsonResponse(200, {}));
    client.setCsrfToken("abc123");
    await client.request(method, "/x", { body: { a: 1 } });
    expect((lastInit(fetchImpl).headers as Record<string, string>)["X-CSRF-Token"]).toBe("abc123");
  });

  it("falls back to the csrf cookie when no token was set", async () => {
    const { client, fetchImpl } = setup(jsonResponse(200, {}), { cookieSource: () => "a=b; __Host-scb_csrf=from%20cookie; c=d" });
    await client.post("/x", {});
    expect((lastInit(fetchImpl).headers as Record<string, string>)["X-CSRF-Token"]).toBe("from cookie");
  });

  it("sends no CSRF header when there is no token at all", async () => {
    const { client, fetchImpl } = setup(jsonResponse(200, {}));
    await client.post("/x", {});
    expect((lastInit(fetchImpl).headers as Record<string, string>)["X-CSRF-Token"]).toBeUndefined();
  });

  it("serialises JSON bodies and skips empty query values", async () => {
    const { client, fetchImpl } = setup(jsonResponse(200, {}));
    await client.post("/x", { n: "é" }, { query: { a: 1, b: "", c: undefined, d: null, e: "x y" } });
    expect(fetchImpl.mock.calls[0]![0]).toBe("/api/v1/x?a=1&e=x+y");
    expect(lastInit(fetchImpl).body).toBe('{"n":"é"}');
  });

  it("does not set a JSON content type for multipart uploads", async () => {
    const { client, fetchImpl } = setup(jsonResponse(200, {}));
    const form = new FormData();
    form.set("file", new Blob(["x"]), "a.txt");
    await client.post("/upload", undefined, { form });
    expect((lastInit(fetchImpl).headers as Record<string, string>)["Content-Type"]).toBeUndefined();
    expect(lastInit(fetchImpl).body).toBe(form);
  });

  it("calls onUnauthorized on 401 and still throws", async () => {
    const { client, onUnauthorized } = setup(jsonResponse(401, { error: { code: "unauthenticated", message: "no" }, request_id: "r1" }));
    await expect(client.get("/me")).rejects.toMatchObject({ status: 401, code: "unauthenticated", requestId: "r1" });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("does not redirect on 401 when skipAuthRedirect is set (bad login)", async () => {
    const { client, onUnauthorized } = setup(jsonResponse(401, { error: { code: "invalid_credentials", message: "x" }, request_id: "r2" }));
    await expect(client.post("/auth/login", {}, { skipAuthRedirect: true })).rejects.toBeInstanceOf(ApiError);
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it("reads the error envelope", async () => {
    const { client } = setup(jsonResponse(400, { error: { code: "bad_request", message: "Nope" }, request_id: "abc" }));
    await expect(client.get("/x")).rejects.toMatchObject({ status: 400, code: "bad_request", requestId: "abc", message: "Nope" });
  });

  it("uses a generic code when the error body is not JSON", async () => {
    const { client } = setup(new Response("<html>502</html>", { status: 502, headers: { "X-Request-ID": "hdr" } }));
    await expect(client.get("/x")).rejects.toMatchObject({ status: 502, code: "http_502", requestId: "hdr" });
  });

  it("ignores hostile envelope shapes", async () => {
    const { client } = setup(jsonResponse(500, { error: { nested: true }, request_id: 7 }));
    await expect(client.get("/x")).rejects.toMatchObject({ code: "http_500", requestId: null });
  });

  it("keeps validation fields and Retry-After", async () => {
    const { client } = setup(
      jsonResponse(422, { error: { code: "validation_error", message: "bad", fields: [{ path: "name", message: "required" }, 5] }, request_id: "v" }, { "Retry-After": "30" }),
    );
    await expect(client.post("/x", {})).rejects.toMatchObject({
      fields: [{ path: "name", message: "required" }],
      retryAfter: 30,
    });
  });

  it("reports a network failure as status 0", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("failed");
    });
    const client = new ApiClient({ fetchImpl: fetchImpl as unknown as typeof fetch, cookieSource: () => "" });
    await expect(client.get("/x")).rejects.toMatchObject({ status: 0, code: "network_error" });
  });

  it("says it is offline when the browser has no connection", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("failed");
    });
    const client = new ApiClient({ fetchImpl: fetchImpl as unknown as typeof fetch, cookieSource: () => "", onlineSource: () => false });
    await expect(client.get("/x")).rejects.toMatchObject({ status: 0, code: "offline", message: "You are offline." });
  });

  it("passes an aborted request through as an abort, not a network failure", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new DOMException("stopped", "AbortError");
    });
    const client = new ApiClient({ fetchImpl: fetchImpl as unknown as typeof fetch, cookieSource: () => "" });
    await expect(client.get("/x")).rejects.toMatchObject({ name: "AbortError" });
  });

  it("explains a 5xx proxy page in plain words and keeps the request id header", async () => {
    const cases: [number, string][] = [
      [502, "The server is not answering right now."],
      [503, "The server is not answering right now."],
      [504, "The server is not answering right now."],
      [500, "The server ran into a problem."],
    ];
    for (const [status, message] of cases) {
      const { client, onUnauthorized } = setup(new Response("<html>bad gateway</html>", { status, headers: { "X-Request-ID": "req-9" } }));
      await expect(client.get("/x")).rejects.toMatchObject({ status, code: `http_${status}`, message, requestId: "req-9" });
      expect(onUnauthorized).not.toHaveBeenCalled();
    }
  });

  it("forgets the CSRF token when the session ends", async () => {
    let status = 401;
    const { client, fetchImpl, onUnauthorized } = setup(() => (status === 401 ? jsonResponse(401, { error: "unauthenticated" }) : jsonResponse(200, {})));
    client.setCsrfToken("old");
    await expect(client.post("/x")).rejects.toBeInstanceOf(ApiError);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    status = 200;
    await client.post("/x");
    expect((lastInit(fetchImpl).headers as Record<string, string>)["X-CSRF-Token"]).toBeUndefined();
  });

  it("returns undefined for 204 and empty bodies", async () => {
    const { client } = setup(() => new Response(null, { status: 204 }));
    await expect(client.delete("/x")).resolves.toBeUndefined();
  });

  it("rejects a 200 with a broken JSON body", async () => {
    const { client } = setup(new Response("{not json", { status: 200 }));
    await expect(client.get("/x")).rejects.toMatchObject({ code: "invalid_response" });
  });

  it("passes error text through untouched (rendering escapes it)", async () => {
    const { client } = setup(jsonResponse(400, { error: { code: "x", message: "<img src=x onerror=alert(1)>" }, request_id: "r" }));
    await expect(client.get("/x")).rejects.toMatchObject({ message: "<img src=x onerror=alert(1)>" });
  });

  it("reports a refused area (403 forbidden) but not a failed CSRF check or other errors", async () => {
    const cases: [Response, number][] = [
      [jsonResponse(403, { error: { code: "forbidden", message: "Your account cannot change bots." }, request_id: "r" }), 1],
      [jsonResponse(403, { error: { code: "csrf_failed", message: "CSRF check failed." }, request_id: "r" }), 0],
      [new Response("<html>proxy says no</html>", { status: 403 }), 0],
      [jsonResponse(409, { error: { code: "conflict", message: "x" }, request_id: "r" }), 0],
      [jsonResponse(401, { error: { code: "unauthenticated", message: "Sign in required." }, request_id: "r" }), 0],
    ];
    for (const [response, expected] of cases) {
      const onForbidden = vi.fn();
      const { client, onUnauthorized } = setup(response, { onForbidden });
      await expect(client.post("/bots", {})).rejects.toBeInstanceOf(ApiError);
      expect(onForbidden).toHaveBeenCalledTimes(expected);
      if (expected) expect(onForbidden.mock.calls[0]![0]).toMatchObject({ status: 403, message: "Your account cannot change bots." });
      expect(onUnauthorized).toHaveBeenCalledTimes(response.status === 401 ? 1 : 0);
    }
  });
});
