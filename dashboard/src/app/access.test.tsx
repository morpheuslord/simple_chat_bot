import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Admin, Ban, Permissions, Provider, Role } from "../api/types";
import { Access } from "../lib/access";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { App } from "./App";

const none = Access.none.permissions;
const custom = (p: Partial<Permissions>) => sampleUser("custom", { permissions: { ...none, ...p } });
const page = (items: unknown[] = []) => json(200, { items, next_cursor: null });
const overview = { range: "24h", series: [], totals: { messages: 0, answered: 0, deflected: 0, blocked: 0, verifications: 0 }, spend: { today_usd: "0", per_bot: [] }, pending: { held_items: 0, permanent_review: 0, failed_sources: 0 } };
const ban: Ban = { id: "b1", network: "203.0.113.7/32", ip_hash: "h", scope: "install", bot_id: null, kind: "manual", reason: "spam", starts_at: "2026-01-01T00:00:00Z", ends_at: null, created_by: null, flagged_for_permanent: true, evidence_request_ids: [], lifted_at: null, active: true, reference: "B-0000B001", signals: [], false_positive: false, lift_note: null, hard_points: 0, soft_points: 0, medium_events: 0 };
const provider: Provider = { id: "p1", name: "Main", kind: "openai", base_url: null, enabled: true, credentials_set: true, credential_fields_set: ["api_key"], created_at: "", updated_at: "" };
const settings = {
  gateway_policy: { score_half_life_minutes: 60, warn_at: 10, throttle_at: 20, ban_at: 35, throttle_seconds: 30, ban_escalation_hours: [1, 24, 168], permanent_flag_after: 3, permanent_flag_window_days: 30 },
  answer_mode: "single_pass",
  test_spend_cap_usd: "1.00",
  defaults: { limits: { max_message_chars: 500, messages_per_session: 10, bot_messages_per_minute: 60, daily_spend_cap_usd: "2.00", history_turns: 4, max_output_tokens: 400, answer_timeout_s: 15 } },
  environment: { chat_domain: "c", retention_days: 30, turnstile_site_key: "k", turnstile_secret_set: true, master_key_set: true, cloudflare_access_enabled: false },
};

/** A signed-in backend that answers every read the pages make; `extra` handles anything else first. */
function signedIn(who: Admin | (() => Admin), extra: Route = () => undefined): Route {
  return (m, p, body) => {
    const hit = extra(m, p, body);
    if (hit) return hit;
    if (p === "/auth/me") return json(200, { admin: typeof who === "function" ? who() : who, csrf_token: "c" });
    if (p === "/overview") return json(200, overview);
    if (p === "/bans") return page([ban]);
    if (p === "/bans/permanent-review") return page([ban]);
    if (p === "/exemptions") return page([{ id: "x1", network: "10.0.0.0/8", note: "office", created_by: null, created_at: "2026-01-01T00:00:00Z" }]);
    if (p === "/providers") return page([provider]);
    if (p === "/prices") return page([]);
    if (p === "/settings") return json(200, settings);
    if (p === "/bots") return page([{ id: "bot1", name: "Sales bot" }]);
    if (p === "/bots/bot1/sources") return page([{ id: "s1", bot_id: "bot1", kind: "url", origin: "https://example.com", filename: null, settings: {}, status: "ready", error: null, last_ingested_at: null, counts: { chunks: 1, held: 0, excluded: 0, images: 0 }, created_at: "" }]);
    if (p === "/bots/bot1/test-sets") return page([]);
    if (p === "/requests" || p === "/admins") return page([]);
    return undefined;
  };
}

const navLinks = async () => {
  const nav = await screen.findByRole("navigation", { name: "Main" });
  return within(nav).queryAllByRole("link").map((a) => a.textContent);
};
// Access and security is for everyone signed in, so it ends every list.
const ALL = ["Overview", "Requests", "Bans", "Bots", "Knowledge", "Playground", "Cost analysis", "Providers & pricing", "Settings", "Users", "Access and security"];

describe("Navigation follows the signed-in role", () => {
  it.each<[Role, string[]]>([
    ["owner", ALL],
    ["editor", ["Overview", "Requests", "Bans", "Bots", "Knowledge", "Playground", "Cost analysis", "Providers & pricing", "Access and security"]],
    ["viewer", ["Overview", "Requests", "Bans", "Bots", "Knowledge", "Playground", "Cost analysis", "Access and security"]],
  ])("shows %s the right links", async (role, links) => {
    renderWithApi(<App />, signedIn(sampleUser(role)));
    await waitFor(async () => expect(await navLinks()).toEqual(links));
    expect(screen.getByRole("link", { name: /Your account/ })).toHaveTextContent(Access.roleInfo[role].label);
  });

  it("shows a custom user only their areas and opens the first one", async () => {
    renderWithApi(<App />, signedIn(custom({ cost: "view", settings: "edit" })));
    await waitFor(async () => expect(await navLinks()).toEqual(["Cost analysis", "Settings", "Access and security"]));
    expect(await screen.findByRole("heading", { name: "Cost analysis" })).toBeInTheDocument();
  });

  it.each<[string, unknown]>([
    ["no areas", { ...none }],
    ["garbage levels", { bots: "EDIT", requests: "admin", users: 1, cost: null }],
    ["unknown areas only", { everything: "edit", root: "edit" }],
    ["no map at all", undefined],
    ["a string", "edit"],
  ])("treats %s as no access and still offers the account page", async (_name, permissions) => {
    renderWithApi(<App />, signedIn({ ...sampleUser("custom"), permissions: permissions as Permissions }));
    expect(await screen.findByRole("heading", { name: "No access yet" })).toBeInTheDocument();
    expect(await navLinks()).toEqual(["Access and security"]);
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /Your account/ }).length).toBeGreaterThan(0);
  });

  it("treats an unknown role as custom, using the areas the server listed", async () => {
    renderWithApi(<App />, signedIn({ ...sampleUser("custom"), role: "superuser" as Role, permissions: { ...none, bans: "view" } }));
    await waitFor(async () => expect(await navLinks()).toEqual(["Bans", "Access and security"]));
  });

  it.each([
    ["/settings", "Settings"],
    ["/users", "Users"],
    ["/admins", "Users"],
    ["/providers", "Providers & pricing"],
  ])("shows a no-access page instead of %s for a viewer", async (path, title) => {
    const { calls } = renderWithApi(<App />, signedIn(sampleUser("viewer")), path);
    expect(await screen.findByRole("heading", { name: title })).toBeInTheDocument();
    expect(screen.getByText(/has no access to/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to a page you can use" })).toHaveAttribute("href", "/");
    // Nothing behind the guard was requested.
    expect(calls.some((c) => ["/settings", "/admins", "/providers"].includes(c.path))).toBe(false);
  });

  it("opens Your account for every role and lists their access", async () => {
    renderWithApi(<App />, signedIn(sampleUser("viewer")), "/account");
    expect(await screen.findByRole("heading", { name: "Your account" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Bots: View" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Settings: No access" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Bots: Edit" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Change password" })).toBeDisabled();
  });

  it("does not ask for providers or bots lists the account cannot read", async () => {
    const { calls } = renderWithApi(<App />, signedIn(custom({ cost: "view" })), "/cost");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("tab", { name: "Calculator" }));
    expect(await screen.findByText(/Picking models needs view access/)).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/providers" || c.path === "/prices" || c.path === "/bots")).toBe(false);
  });
});

describe("View-only pages have no enabled change controls", () => {
  const visibleEnabledButtons = () =>
    screen
      .queryAllByRole("button")
      .filter((b) => !(b as HTMLButtonElement).disabled)
      .map((b) => b.textContent);

  it("bans", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedIn(sampleUser("viewer")), "/bans");
    expect(await screen.findByText("203.0.113.7/32")).toBeInTheDocument();
    expect(screen.getByText(/View only\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Ban" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Lift" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Lift — it was a mistake" })).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Permanent review" }));
    await screen.findByText("203.0.113.7/32");
    expect(screen.queryByRole("button", { name: /Make permanent|Dismiss flag/ })).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Exempt list" }));
    expect(await screen.findByText("10.0.0.0/8")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add|Remove/ })).toBeNull();
    expect(visibleEnabledButtons()).toEqual(expect.not.arrayContaining(["Ban", "Lift", "Lift — it was a mistake", "Add", "Remove", "Make permanent", "Dismiss flag"]));
  });

  it("hides score history from bans-only accounts", async () => {
    renderWithApi(<App />, signedIn(custom({ bans: "edit" })), "/bans");
    expect(await screen.findByRole("button", { name: "Ban" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Score history" })).toBeNull();
  });

  it("knowledge", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedIn(sampleUser("viewer")), "/knowledge");
    await screen.findByRole("option", { name: "Sales bot" });
    await user.selectOptions(screen.getByLabelText("Bot"), "bot1");
    expect(await screen.findByText("https://example.com")).toBeInTheDocument();
    expect(screen.queryByLabelText("Choose files")).toBeNull();
    expect(screen.queryByRole("button", { name: /Add source|Re-ingest|Delete/ })).toBeNull();
  });

  it("knowledge without bots access explains why no bot can be picked", async () => {
    renderWithApi(<App />, signedIn(custom({ knowledge: "edit" })), "/knowledge");
    expect(await screen.findByText(/needs view access to Bots/)).toBeInTheDocument();
  });

  it("playground offers only reading test sets", async () => {
    renderWithApi(<App />, signedIn(sampleUser("viewer")), "/playground");
    expect(await screen.findByText(/View only\./)).toBeInTheDocument();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Test sets"]);
    expect(screen.queryByRole("button", { name: /Run|Compare/ })).toBeNull();
  });

  it("providers", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedIn(sampleUser("editor")), "/providers");
    expect(await screen.findByText("Main")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add provider|Test|Replace credentials|Disable|Delete/ })).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Price table" }));
    expect(screen.queryByRole("button", { name: /Save price|Import built-in prices/ })).toBeNull();
  });

  it("settings", async () => {
    renderWithApi(<App />, signedIn(custom({ settings: "view" })), "/settings");
    expect(await screen.findByText(/View only\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save settings" })).toBeNull();
    expect(screen.getByRole("button", { name: "Rotate signing key now" })).toBeDisabled();
    expect(screen.getByLabelText("Warn at score")).toBeDisabled();
  });

  it("editors still get every control where they have edit", async () => {
    renderWithApi(<App />, signedIn(sampleUser("editor")), "/bans");
    expect(await screen.findByRole("button", { name: "Ban" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Lift" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lift — it was a mistake" })).toBeInTheDocument();
    expect(screen.queryByText(/View only\./)).toBeNull();
  });
});

describe("Access changes mid-session", () => {
  it("shows the refusal, re-reads /auth/me and updates the menu", async () => {
    const user = userEvent.setup();
    let current = sampleUser("owner");
    const { calls } = renderWithApi(
      <App />,
      signedIn(() => current, (m, p) => {
        if (m === "POST" && p === "/bans") {
          current = sampleUser("viewer"); // demoted elsewhere, session somehow kept
          return json(403, { error: { code: "forbidden", message: "Your account cannot change bans." }, request_id: "r403" });
        }
        return undefined;
      }),
      "/bans",
    );
    await user.type(await screen.findByLabelText("IP or CIDR"), "203.0.113.9");
    await user.type(screen.getByLabelText("Reason"), "spam");
    await user.click(screen.getByRole("button", { name: "Ban" }));
    // The ban form is gone with the edit access, so the shell notice carries the server's reason.
    expect(await screen.findByText(/^Your account cannot change bans\. Your access changed while you were signed in/)).toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/auth/me").length).toBe(2);
    await waitFor(async () => expect(await navLinks()).not.toContain("Settings"));
    expect(screen.getByText(/View only\./)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(/Your access changed/)).toBeNull();
  });

  it("stays quiet when a 403 did not change anything", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedIn(sampleUser("owner"), (m, p) => (m === "POST" && p === "/bans" ? json(403, { error: { code: "forbidden", message: "Your account cannot change bans." }, request_id: "r" }) : undefined)), "/bans");
    await user.type(await screen.findByLabelText("IP or CIDR"), "203.0.113.9");
    await user.type(screen.getByLabelText("Reason"), "spam");
    await user.click(screen.getByRole("button", { name: "Ban" }));
    expect(await screen.findByText("Your account cannot change bans.")).toBeInTheDocument();
    expect(screen.queryByText(/Your access changed/)).toBeNull();
  });

  it("goes to sign-in when the sessions were ended (401)", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedIn(sampleUser("owner"), (m, p) => (m === "POST" && p === "/bans" ? json(401, { error: { code: "unauthenticated", message: "Sign in required." }, request_id: "r" }) : undefined)), "/bans");
    await user.type(await screen.findByLabelText("IP or CIDR"), "203.0.113.9");
    await user.type(screen.getByLabelText("Reason"), "spam");
    await user.click(screen.getByRole("button", { name: "Ban" }));
    expect(await screen.findByRole("button", { name: "Continue" })).toBeInTheDocument();
  });

  it("goes to sign-in when the re-read after a 403 finds the session gone", async () => {
    const user = userEvent.setup();
    let gone = false;
    renderWithApi(
      <App />,
      (m, p, body) => {
        if (p === "/auth/me" && gone) return json(401, { error: { code: "unauthenticated", message: "Sign in required." }, request_id: "r" });
        if (m === "POST" && p === "/bans") {
          gone = true;
          return json(403, { error: { code: "forbidden", message: "Your account cannot change bans." }, request_id: "r" });
        }
        return signedIn(sampleUser("owner"))(m, p, body);
      },
      "/bans",
    );
    await user.type(await screen.findByLabelText("IP or CIDR"), "203.0.113.9");
    await user.type(screen.getByLabelText("Reason"), "spam");
    await user.click(screen.getByRole("button", { name: "Ban" }));
    expect(await screen.findByRole("button", { name: "Continue" })).toBeInTheDocument();
  });

  it("does not treat a failed CSRF check as an access change", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<App />, signedIn(sampleUser("owner"), (m, p) => (m === "POST" && p === "/bans" ? json(403, { error: { code: "csrf_failed", message: "CSRF check failed." }, request_id: "r" }) : undefined)), "/bans");
    await user.type(await screen.findByLabelText("IP or CIDR"), "203.0.113.9");
    await user.type(screen.getByLabelText("Reason"), "spam");
    await user.click(screen.getByRole("button", { name: "Ban" }));
    expect(await screen.findByText("CSRF check failed.")).toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/auth/me").length).toBe(1);
  });
});
