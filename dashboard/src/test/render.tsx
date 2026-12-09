import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { AdminApi } from "../api/admin";
import { ApiClient } from "../api/client";
import { AppProviders, type Services } from "../app/context";

export type Route = (method: string, path: string, body: unknown) => Response | undefined;

export function json(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** Renders a tree with a fake backend: `route` answers each request or returns undefined for a 404. */
export function renderWithApi(ui: ReactElement, route: Route, path = "/") {
  const calls: { method: string; path: string; body: unknown; headers: Record<string, string> }[] = [];
  const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input).replace(/^\/api\/v1/, "");
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
    calls.push({ method, path: url, body, headers: (init?.headers ?? {}) as Record<string, string> });
    return route(method, url.split("?")[0]!, body) ?? json(404, { error: { code: "not_found", message: "no" }, request_id: "t" });
  });
  let fire: () => void = () => undefined;
  const client = new ApiClient({ fetchImpl: fetchImpl as unknown as typeof fetch, onUnauthorized: () => fire(), cookieSource: () => "" });
  const services = { api: new AdminApi(client), signal: { fire: () => fire(), listen: (fn: (() => void) | null) => { fire = fn ?? (() => undefined); } } } as unknown as Services;
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <AppProviders services={services}>{ui}</AppProviders>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...result, calls };
}
