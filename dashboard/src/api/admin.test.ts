import { describe, expect, it, vi } from "vitest";
import { AdminApi } from "./admin";
import { ApiClient, ApiError } from "./client";

function source(id: string) {
  return { id, bot_id: "b1", kind: "file", status: "queued" };
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** An AdminApi whose fetch answers each upload with `answer(n)` for the n-th request. */
function setup(answer: (n: number) => Response) {
  let n = 0;
  const forms: FormData[] = [];
  const fetchImpl = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
    forms.push(init?.body as FormData);
    return answer(n++);
  });
  const client = new ApiClient({ fetchImpl: fetchImpl as unknown as typeof fetch, onUnauthorized: vi.fn(), cookieSource: () => "" });
  return { api: new AdminApi(client), fetchImpl, forms };
}

const file = (name: string, text = "x") => new File([text], name, { type: "text/plain" });

describe("AdminApi.uploadFiles", () => {
  it("sends each file in its own request, in order, and merges the results", async () => {
    const { api, fetchImpl, forms } = setup((n) => json(202, { items: [source(`s${n}`)] }));
    const seen: string[] = [];
    const out = await api.uploadFiles("b1", [file("a.txt"), file("b.pdf"), file("c.md")], (i, f) => seen.push(`${i}:${f.name}`));
    expect(fetchImpl).toHaveBeenCalledTimes(3);
    expect(forms.map((f) => (f.getAll("files") as File[]).map((x) => x.name))).toEqual([["a.txt"], ["b.pdf"], ["c.md"]]);
    expect(String(fetchImpl.mock.calls[0]![0])).toBe("/api/v1/bots/b1/sources/files");
    expect(out.items.map((s) => s.id)).toEqual(["s0", "s1", "s2"]);
    expect(seen).toEqual(["0:a.txt", "1:b.pdf", "2:c.md"]);
  });

  it("stops at the first refusal and does not send the rest", async () => {
    const { api, fetchImpl } = setup((n) =>
      n === 1 ? json(413, { error: { code: "payload_too_large", message: "Files may be at most 1 GB." }, request_id: "r" }) : json(202, { items: [source(`s${n}`)] }),
    );
    const err = await api.uploadFiles("b1", [file("a.txt"), file("huge.pdf"), file("c.md")]).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(413);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  it("works without a progress callback and with no files at all", async () => {
    const { api, fetchImpl } = setup(() => json(202, { items: [source("only")] }));
    await expect(api.uploadFiles("b1", [file("a.txt")])).resolves.toEqual({ items: [source("only")] });
    await expect(api.uploadFiles("b1", [])).resolves.toEqual({ items: [] });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it("keeps hostile file names as plain form data", async () => {
    const { api, forms } = setup(() => json(202, { items: [] }));
    await api.uploadFiles("b1", [file('../../etc/passwd"<script>.txt')]);
    expect((forms[0]!.get("files") as File).name).toBe('../../etc/passwd"<script>.txt');
  });
});

describe("AdminApi IP reputation", () => {
  it("reads and saves the AbuseIPDB settings and looks up one address, refreshing only when asked", async () => {
    const seen: { url: string; method: string; body: unknown }[] = [];
    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      seen.push({ url: String(input), method: init?.method ?? "GET", body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined });
      return json(200, {});
    });
    const api = new AdminApi(new ApiClient({ fetchImpl: fetchImpl as unknown as typeof fetch, onUnauthorized: vi.fn(), cookieSource: () => "" }));
    await api.ipIntelSettings();
    await api.updateIpIntelSettings({ api_key: null, max_age_days: 30 });
    await api.ipReputation("2001:db8::1");
    await api.ipReputation("203.0.113.7", true);
    expect(seen).toEqual([
      { url: "/api/v1/ip-intel/settings", method: "GET", body: undefined },
      { url: "/api/v1/ip-intel/settings", method: "PUT", body: { api_key: null, max_age_days: 30 } },
      { url: "/api/v1/ip-intel/lookup?ip=2001%3Adb8%3A%3A1&refresh=false", method: "GET", body: undefined },
      { url: "/api/v1/ip-intel/lookup?ip=203.0.113.7&refresh=true", method: "GET", body: undefined },
    ]);
  });

  it("raises the API's own error code for a lookup that fails", async () => {
    const fetchImpl = vi.fn(async () => json(409, { error: { code: "ip_intel_not_configured", message: "No key" } }));
    const api = new AdminApi(new ApiClient({ fetchImpl: fetchImpl as unknown as typeof fetch, onUnauthorized: vi.fn(), cookieSource: () => "" }));
    await expect(api.ipReputation("203.0.113.7")).rejects.toMatchObject({ status: 409, code: "ip_intel_not_configured" });
    await expect(api.ipReputation("203.0.113.7")).rejects.toBeInstanceOf(ApiError);
  });
});
