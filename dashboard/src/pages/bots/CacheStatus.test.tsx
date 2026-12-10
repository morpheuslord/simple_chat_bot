import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { BotCacheStats } from "../../api/types";
import { sampleUser } from "../../test/fixtures";
import { json, renderWithApi, type Route } from "../../test/render";
import { CacheStatus } from "./steps";

const stats = (over: Partial<BotCacheStats> = {}): BotCacheStats => ({
  enabled: true, entries: 12, hits: 30, misses: 10, hit_rate: 0.75, last_cleared_at: null, ttl_hours: 168, max_entries: 500, top: [], ...over,
});

function setup(readOnly: boolean, clear: () => Response = () => json(200, stats({ entries: 0, hits: 0, misses: 0, hit_rate: null, last_cleared_at: "2026-12-10T10:00:00Z" }))) {
  const route: Route = (method, p) => {
    if (p === "/auth/me") return json(200, { admin: sampleUser("owner"), csrf_token: "c" });
    if (p === "/bots/b1/cache" && method === "GET") return json(200, stats());
    if (p === "/bots/b1/cache/clear" && method === "POST") return clear();
    return undefined;
  };
  return renderWithApi(<CacheStatus botId="b1" readOnly={readOnly} />, route, "/");
}

describe("CacheStatus", () => {
  it("shows the counts and clears the cache for editors", async () => {
    const r = setup(false);
    expect(await screen.findByText(/12 cached · 30 hits · 10 misses · hit rate 75/)).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Clear cache" }));
    await waitFor(() => expect(screen.getByText(/0 cached · 0 hits · 0 misses · hit rate –/)).toBeInTheDocument());
    expect(screen.getByText(/cleared/)).toBeInTheDocument();
    expect(r.calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual(["/bots/b1/cache/clear"]);
  });

  it("hides the clear button when view only", async () => {
    setup(true);
    expect(await screen.findByText(/12 cached/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clear cache" })).toBeNull();
  });

  it("shows the server's error when clearing fails", async () => {
    setup(false, () => json(503, { error: { code: "unavailable", message: "The answer cache can't be reached right now." }, request_id: "r" }));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Clear cache" }));
    expect(await screen.findByText(/can't be reached/)).toBeInTheDocument();
    expect(screen.getByText(/12 cached/)).toBeInTheDocument();
  });
});
