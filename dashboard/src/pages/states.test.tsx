import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Admin } from "../api/types";
import { sampleBot, sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { BansPage } from "./Bans";
import { BotsPage } from "./Bots";
import { CostPage } from "./Cost";
import { KnowledgePage } from "./Knowledge";
import { OverviewPage } from "./Overview";
import { PlaygroundPage } from "./Playground";
import { ProvidersPage } from "./Providers";
import { RequestsPage } from "./Requests";
import { SettingsPage } from "./Settings";

/*
 * Empty, loading and error states: each one says what is going on and offers the next step.
 */

const page = (items: unknown[] = []) => json(200, { items, next_cursor: null });
const serverDown = () => json(503, { error: { code: "unavailable", message: "The service is unavailable." }, request_id: "req-503" });

function backend(me: Admin, routes: Record<string, () => Response>): Route {
  return (_m, p) => {
    if (p === "/auth/me") return json(200, { admin: me, csrf_token: "c" });
    return routes[p]?.();
  };
}

const owner = sampleUser("owner");
const viewer = sampleUser("viewer");
const quietOverview = {
  range: "24h",
  series: [],
  totals: { messages: 0, answered: 0, deflected: 0, blocked: 0, verifications: 0 },
  spend: { today_usd: "0", per_bot: [] },
  pending: { held_items: 0, permanent_review: 0, failed_sources: 0 },
};

describe("Bots", () => {
  it("invites an editor to create the first bot", async () => {
    renderWithApi(<BotsPage />, backend(owner, { "/bots": () => page() }));
    expect(await screen.findByText(/You have no bots yet/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Create your first bot" })).toHaveAttribute("href", "/bots/new");
  });

  it("tells a viewer who can create one instead of offering a link", async () => {
    renderWithApi(<BotsPage />, backend(viewer, { "/bots": () => page() }));
    expect(await screen.findByText(/Someone with edit access to Bots can create the first one/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Create your first bot" })).toBeNull();
  });

  it("labels each cell for the stacked phone layout and says Enabled in sentence case", async () => {
    renderWithApi(<BotsPage />, backend(owner, { "/bots": () => page([sampleBot]) }));
    const name = await screen.findByRole("link", { name: "Sales bot" });
    const row = name.closest("tr")!;
    expect(within(row).getByText("Enabled")).toBeInTheDocument();
    expect(row.querySelector('[data-label="Allowed sites"]')).toHaveTextContent("2");
    expect(name.closest("table")).toHaveClass("stack-table");
  });

  it("explains a bot that cannot be loaded and offers a retry and a way back", async () => {
    const user = userEvent.setup();
    let calls = 0;
    const { calls: log } = renderWithApi(
      <BotsPage />,
      backend(owner, { [`/bots/${sampleBot.id}`]: () => (++calls === 1 ? serverDown() : json(200, sampleBot)), "/bots": () => page([sampleBot]) }),
      `/${sampleBot.id}`,
    );
    expect(await screen.findByRole("heading", { name: "Bot not available" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("The service is unavailable.");
    expect(screen.getByRole("link", { name: "Back to bots" })).toHaveAttribute("href", "/bots");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Sales bot" })).toBeInTheDocument();
    expect(log.filter((c) => c.path === `/bots/${sampleBot.id}`)).toHaveLength(2);
  });
});

describe("Overview", () => {
  it("replaces empty charts with a note and points an owner at the next step", async () => {
    renderWithApi(<OverviewPage />, backend(owner, { "/overview": () => json(200, quietOverview), "/bots": () => page() }));
    expect(await screen.findByText(/No visitor messages in this range yet/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Requests over time/ })).toBeNull();
    expect(screen.getByRole("link", { name: "Create a bot" })).toHaveAttribute("href", "/bots/new");
  });

  it("shows the error with a retry when the overview fails to load", async () => {
    const user = userEvent.setup();
    let calls = 0;
    renderWithApi(<OverviewPage />, backend(owner, { "/overview": () => (++calls === 1 ? serverDown() : json(200, quietOverview)), "/bots": () => page() }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/The admin API may be restarting/);
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/No visitor messages in this range yet/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("Requests", () => {
  it("says when nothing has arrived yet", async () => {
    renderWithApi(<RequestsPage />, backend(owner, { "/requests": () => page(), "/bots": () => page() }));
    const note = await screen.findByText(/No requests yet\. They appear here as soon as a visitor sends a message/);
    expect(within(note.closest(".empty") as HTMLElement).queryByRole("button")).toBeNull();
  });

  it("offers to clear filters when they hide everything", async () => {
    const user = userEvent.setup();
    renderWithApi(<RequestsPage />, backend(owner, { "/requests": () => page(), "/bots": () => page() }));
    await screen.findByText(/No requests yet/);
    await user.type(screen.getByLabelText("Country code"), "de");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByText(/No requests match these filters/)).toBeInTheDocument();
    const empty = screen.getByText(/No requests match these filters/).closest(".empty")!;
    await user.click(within(empty as HTMLElement).getByRole("button", { name: "Clear filters" }));
    expect(await screen.findByText(/No requests yet/)).toBeInTheDocument();
  });
});

describe("Cost", () => {
  it("says nothing was spent instead of drawing an empty chart", async () => {
    const empty = { group_by: "day", from: "", to: "", rows: [], summary: { total_usd: "0", answered_messages: 0, cost_per_answered_usd: null, refusal_share: 0, abuse_share: 0 }, cap: [], top_sessions: [], unpriced_models: [] };
    renderWithApi(<CostPage />, backend(owner, { "/cost/actual": () => json(200, empty), "/bots": () => page() }));
    expect(await screen.findByText(/Nothing has been spent yet/)).toBeInTheDocument();
    expect(screen.getByText(/None of your bots has a daily spend cap/)).toBeInTheDocument();
    expect(screen.getByText(/No conversations in this range/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Spend by/ })).toBeNull();
  });
});

describe("Bans", () => {
  it("explains how bans happen when there are none", async () => {
    renderWithApi(<BansPage />, backend(owner, { "/bans": () => page() }));
    expect(await screen.findByText(/Nobody is banned right now/)).toBeInTheDocument();
  });

  it("shows ban types in sentence case", async () => {
    const ban = { id: "b1", network: "203.0.113.7/32", ip_hash: "h", scope: "install", bot_id: null, kind: "temporary", reason: "spam", starts_at: "2026-01-01T00:00:00Z", ends_at: null, created_by: null, flagged_for_permanent: true, evidence_request_ids: [], lifted_at: null, active: true };
    renderWithApi(<BansPage />, backend(owner, { "/bans": () => page([ban]) }));
    const row = (await screen.findByText("203.0.113.7/32")).closest("tr")!;
    expect(within(row).getByText("Temporary")).toBeInTheDocument();
    expect(within(row).getByText("Flagged")).toBeInTheDocument();
    expect(within(row).getByText("When you lift it")).toBeInTheDocument();
  });
});

describe("Providers", () => {
  it("invites an editor to add the first provider", async () => {
    renderWithApi(<ProvidersPage />, backend(owner, { "/providers": () => page() }));
    expect(await screen.findByText(/No providers yet\. Add one with its API key/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Add provider" })).toHaveLength(2);
  });

  it("names services in plain words", async () => {
    const provider = { id: "p1", name: "Local", kind: "openai_compatible", base_url: null, enabled: false, credentials_set: false, credential_fields_set: [], created_at: "", updated_at: "" };
    renderWithApi(<ProvidersPage />, backend(owner, { "/providers": () => page([provider]) }));
    const row = (await screen.findByText("Local")).closest("tr")!;
    expect(within(row).getByText("OpenAI-compatible")).toBeInTheDocument();
    expect(within(row).getByText("No keys saved")).toBeInTheDocument();
    expect(within(row).getByText("Disabled")).toBeInTheDocument();
  });
});

describe("Settings", () => {
  it("keeps the page title and offers a retry when settings fail to load", async () => {
    renderWithApi(<SettingsPage />, backend(owner, { "/settings": serverDown }));
    expect(await screen.findByRole("heading", { name: "Settings" })).toBeInTheDocument();
    expect(screen.getByText(/could not be loaded/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled();
  });
});

describe("Pages that need a bot first", () => {
  it("Knowledge says what to add when a bot has no sources", async () => {
    const user = userEvent.setup();
    renderWithApi(<KnowledgePage />, backend(owner, { "/bots": () => page([sampleBot]), [`/bots/${sampleBot.id}/sources`]: () => page() }));
    expect(await screen.findByText(/Choose a bot above/)).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Bot"), await screen.findByRole("option", { name: "Sales bot" }));
    expect(await screen.findByText(/This bot has nothing to answer from yet\. Upload a file or add a web page above/)).toBeInTheDocument();
  });

  it("Playground explains test sets when a bot has none", async () => {
    const user = userEvent.setup();
    renderWithApi(<PlaygroundPage />, backend(owner, { "/bots": () => page([sampleBot]), [`/bots/${sampleBot.id}/test-sets`]: () => page() }));
    await user.click(screen.getByRole("tab", { name: "Test sets" }));
    await user.selectOptions(screen.getByLabelText("Bot"), await screen.findByRole("option", { name: "Sales bot" }));
    expect(await screen.findByText(/This bot has no test sets yet\. Name one below/)).toBeInTheDocument();
    expect(screen.getByLabelText("New test set")).toBeInTheDocument();
  });
});
