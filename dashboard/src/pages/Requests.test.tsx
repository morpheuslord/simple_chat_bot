import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { IpReputation, RequestRow } from "../api/types";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { RequestDrawer, RequestsPage } from "./Requests";

/*
 * The request drawer shows AbuseIPDB's view of the sender's address under "IP address".
 */

function row(extra: Partial<RequestRow> = {}): RequestRow {
  return {
    id: 7,
    at: "2026-12-14T09:00:00Z",
    bot_id: "bot1",
    bot_name: "Sales bot",
    session_id: "sess-1",
    ip: "198.51.100.23",
    ip_hash: "hash-1",
    country: "DE",
    kind: "chat",
    label: "answered",
    event: null,
    message: "How much is the pro plan?",
    reply: "It is 20 a month.",
    outcome: "replied",
    score_delta: 0,
    details: {},
    usage: [],
    totals: { input_tokens: 120, output_tokens: 40, cost_usd: "0.0004", latency_ms: 900 },
    ...extra,
  };
}

const reputation: IpReputation = {
  ip: "198.51.100.23", abuse_confidence_score: 3, total_reports: 1, distinct_reporters: 1, last_reported_at: "2026-11-01T00:00:00Z",
  country_code: "DE", usage_type: "Fixed Line ISP", isp: "Example Telecom", domain: "example.de", hostnames: ["dsl-23.example.de"],
  is_tor: false, is_whitelisted: false, categories: [], checked_at: new Date().toISOString(), cached: false,
  report_url: "https://www.abuseipdb.com/check/198.51.100.23",
};

function backend(request: RequestRow): Route {
  return (_m, p) => {
    if (p === "/auth/me") return json(200, { admin: sampleUser("owner"), csrf_token: "c" });
    if (p === "/requests") return json(200, { items: [request], next_cursor: null });
    if (p === `/requests/${request.id}`) return json(200, request);
    if (p === "/ip-intel/lookup") return json(200, reputation);
    return undefined;
  };
}

describe("Request drawer: IP reputation", () => {
  it("shows the address's reputation under IP address", async () => {
    const { calls } = renderWithApi(<RequestDrawer id={7} onClose={() => undefined} />, backend(row()));
    const drawer = await screen.findByRole("dialog", { name: "Request #7" });
    const ipValue = (await within(drawer).findByText("IP address")).nextElementSibling as HTMLElement;
    expect(within(ipValue).getByText("198.51.100.23")).toHaveClass("mono");
    const panel = await within(ipValue).findByRole("region", { name: "AbuseIPDB reputation for 198.51.100.23" });
    expect(await within(panel).findByText("3% abuse confidence")).toHaveClass("warn");
    expect(within(panel).getByText("Fixed Line ISP")).toBeInTheDocument();
    expect(calls.filter((c) => c.path.startsWith("/ip-intel/lookup")).map((c) => c.path)).toEqual(["/ip-intel/lookup?ip=198.51.100.23&refresh=false"]);
  });

  it("shows a dash and asks nothing when only the address's hash was kept", async () => {
    const { calls } = renderWithApi(<RequestDrawer id={7} onClose={() => undefined} />, backend(row({ ip: null })));
    const drawer = await screen.findByRole("dialog", { name: "Request #7" });
    const ipValue = (await within(drawer).findByText("IP address")).nextElementSibling as HTMLElement;
    expect(ipValue).toHaveTextContent(/^—$/);
    await within(drawer).findByText("hash-1");
    expect(within(drawer).queryByRole("region")).toBeNull();
    expect(calls.some((c) => c.path.startsWith("/ip-intel/lookup"))).toBe(false);
  });

  it("opens from the request list and looks up only the opened request", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<RequestsPage />, backend(row()));
    await user.click(await screen.findByRole("row", { name: "Open request 7" }));
    const drawer = await screen.findByRole("dialog", { name: "Request #7" });
    expect(await within(drawer).findByText("3% abuse confidence")).toBeInTheDocument();
    await waitFor(() => expect(calls.filter((c) => c.path.startsWith("/ip-intel/lookup"))).toHaveLength(1));
  });
});
