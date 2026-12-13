import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Provider } from "../api/types";
import { ErrorNote } from "../components/ui";
import { ApiError } from "../api/client";
import { json, renderWithApi, type Route } from "../test/render";
import { App } from "./App";
import { ProvidersPage } from "../pages/Providers";
import { SettingsForm } from "../pages/Settings";
import { UserForm } from "../lib/access";
import { sampleUser } from "../test/fixtures";

const admin = sampleUser("owner", { id: "a1", email: "me@example.com" });
const unauth = json(401, { error: { code: "unauthenticated", message: "Sign in" }, request_id: "r" });

describe("App auth flow", () => {
  it("sends a signed-out visitor to the login form", async () => {
    renderWithApi(<App />, (_m, p) => (p === "/auth/me" ? unauth : undefined), "/bots");
    expect(await screen.findByRole("button", { name: "Continue" })).toBeInTheDocument();
  });

  it("completes password then TOTP and sends the CSRF token afterwards", async () => {
    const user = userEvent.setup();
    const route: Route = (_m, p, body) => {
      if (p === "/auth/me") return unauth;
      if (p === "/auth/login") return (body as { password: string }).password === "right-password" ? json(200, { status: "totp_required", insecure_transport: true }) : json(401, { error: { code: "invalid_credentials", message: "Wrong email or password." }, request_id: "r1" });
      if (p === "/auth/totp/verify") return json(200, { admin, csrf_token: "csrf-1" });
      if (p === "/overview") return json(200, { range: "24h", series: [], totals: { messages: 0, answered: 0, deflected: 0, blocked: 0, verifications: 0 }, spend: { today_usd: "0", per_bot: [] }, pending: { held_items: 0, permanent_review: 0, failed_sources: 0 } });
      if (p === "/bots") return json(200, { items: [], next_cursor: null });
      return undefined;
    };
    const { calls } = renderWithApi(<App />, route);
    await user.type(await screen.findByLabelText("Email"), "me@example.com");
    await user.type(screen.getByLabelText("Password"), "bad");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("Wrong email or password.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument(); // still on the form, no redirect loop

    await user.clear(screen.getByLabelText("Password"));
    await user.type(screen.getByLabelText("Password"), "right-password");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText(/Not using HTTPS/)).toBeInTheDocument();
    const code = screen.getByLabelText("6-digit code");
    await user.type(code, "12ab34");
    expect(code).toHaveValue("1234");
    expect(screen.getByRole("button", { name: "Verify" })).toBeDisabled();
    await user.type(code, "56");
    await user.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByText("me@example.com")).toBeInTheDocument();
    const verify = calls.find((c) => c.path === "/auth/totp/verify")!;
    expect(verify.body).toEqual({ code: "123456" });
    await waitFor(() => expect(calls.some((c) => c.path.startsWith("/overview"))).toBe(true));
  });

  it("goes back to login when a later call returns 401", async () => {
    let expired = false;
    const route: Route = (_m, p) => {
      if (p === "/auth/me") return expired ? unauth : json(200, { admin, csrf_token: "c" });
      if (p === "/admins") { expired = true; return unauth; }
      if (p === "/overview") return json(200, { range: "24h", series: [], totals: { messages: 0, answered: 0, deflected: 0, blocked: 0, verifications: 0 }, spend: { today_usd: "0", per_bot: [] }, pending: { held_items: 0, permanent_review: 0, failed_sources: 0 } });
      if (p === "/bots") return json(200, { items: [], next_cursor: null });
      return undefined;
    };
    renderWithApi(<App />, route, "/admins");
    expect(await screen.findByRole("button", { name: "Continue" })).toBeInTheDocument();
    // The sign-in page explains why it is back instead of looking like a fresh visit.
    expect(screen.getByText("Your session ended.")).toBeInTheDocument();
  });

  it("says nothing about an ended session on a first visit", async () => {
    renderWithApi(<App />, (_m, p) => (p === "/auth/me" ? unauth : undefined));
    expect(await screen.findByRole("button", { name: "Continue" })).toBeInTheDocument();
    expect(screen.queryByText("Your session ended.")).not.toBeInTheDocument();
  });
});

describe("Shell navigation", () => {
  const signedIn: Route = (_m, p) => {
    if (p === "/auth/me") return json(200, { admin, csrf_token: "c" });
    if (p === "/admins") return json(200, { items: [admin], next_cursor: null });
    if (p === "/overview") return json(200, { range: "24h", series: [], totals: { messages: 0, answered: 0, deflected: 0, blocked: 0, verifications: 0 }, spend: { today_usd: "0", per_bot: [] }, pending: { held_items: 0, permanent_review: 0, failed_sources: 0 } });
    if (p === "/bots") return json(200, { items: [], next_cursor: null });
    return undefined;
  };

  it("groups the links under labelled sections and shows who is signed in", async () => {
    renderWithApi(<App />, signedIn);
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const groups = within(nav).getAllByRole("list");
    expect(groups.map((g) => g.getAttribute("aria-labelledby") && document.getElementById(g.getAttribute("aria-labelledby")!)?.textContent)).toEqual(["Operate", "Content", "Spend", "System"]);
    expect(within(screen.getByRole("list", { name: "System" })).getAllByRole("link").map((a) => a.textContent)).toEqual(["Settings", "Users", "Access and security"]);
    expect(within(nav).queryByRole("link", { name: "Admins" })).toBeNull();
    expect(screen.getByText("me@example.com")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");
  });

  it.each(["/users", "/admins"])("opens the users page from %s and marks Users as current", async (path) => {
    const { calls } = renderWithApi(<App />, signedIn, path);
    await waitFor(() => expect(screen.getByRole("link", { name: "Users" })).toHaveAttribute("aria-current", "page"));
    await waitFor(() => expect(calls.some((c) => c.path.startsWith("/admins"))).toBe(true));
  });

  it("toggles the narrow-screen menu and closes it after navigating", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedIn);
    const toggle = await screen.findByRole("button", { name: "Menu" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(screen.getByRole("button", { name: "Close" })).toHaveAttribute("aria-expanded", "true");
    await user.click(screen.getByRole("link", { name: "Bans" }));
    expect(screen.getByRole("button", { name: "Menu" })).toHaveAttribute("aria-expanded", "false");
  });
});

describe("ErrorNote", () => {
  it("shows the request id and escapes hostile text", () => {
    const evil = "<img src=x onerror=alert(1)>";
    const { container } = renderWithApi(<ErrorNote error={new ApiError(422, "validation_error", "req-9", evil, [{ path: "a", message: evil }])} />, () => undefined);
    expect(screen.getByText(/req-9/)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getAllByText(evil, { exact: false }).length).toBe(2);
  });
});

describe("Providers page keeps credentials write-only", () => {
  const provider: Provider = { id: "p1", name: "Main <b>OpenAI</b>", kind: "openai", base_url: null, enabled: true, credentials_set: true, credential_fields_set: ["api_key"], created_at: "", updated_at: "" };
  it("shows only which fields are set and offers empty password inputs", async () => {
    const user = userEvent.setup();
    const { container } = renderWithApi(<ProvidersPage />, (_m, p) => (p === "/auth/me" ? json(200, { admin, csrf_token: "c" }) : p === "/providers" ? json(200, { items: [provider], next_cursor: null }) : undefined));
    expect(await screen.findByText("Main <b>OpenAI</b>")).toBeInTheDocument();
    expect(container.querySelector("b")).toBeNull();
    expect(screen.getByText(/set: api_key/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Replace credentials" }));
    const input = screen.getByLabelText(/api_key/);
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveValue("");
    expect(screen.getByRole("button", { name: "Replace" })).toBeDisabled();
  });
});

describe("SettingsForm", () => {
  const settings = {
    gateway_policy: {
      score_half_life_minutes: 60, warn_at: 10, throttle_at: 20, ban_at: 35, throttle_seconds: 30, ban_escalation_hours: [1, 24, 168], permanent_flag_after: 3, permanent_flag_window_days: 30,
      enforcement: "enforce" as const, soft_score_cap: 30, hard_points_for_ban: 10, medium_events_for_ban: 4, signal_window_s: 3600, trusted_after_replies: 5, trusted_point_factor: 0.5,
    },
    answer_mode: "single_pass" as const,
    test_spend_cap_usd: "1.00",
    require_totp: false,
    defaults: { limits: { max_message_chars: 500, messages_per_session: 10, bot_messages_per_minute: 60, daily_spend_cap_usd: "2.00", history_turns: 4, max_output_tokens: 400, answer_timeout_s: 15 } },
    environment: { chat_domain: "c", retention_days: 30, turnstile_site_key: "k", turnstile_secret_set: true, master_key_set: true, cloudflare_access_enabled: false },
  };
  it("accepts the defaults and round-trips them", () => {
    const d = SettingsForm.fromSettings(settings);
    expect(SettingsForm.validate(d)).toEqual({});
    expect(SettingsForm.toPatch(d, settings).gateway_policy.ban_escalation_hours).toEqual([1, 24, 168]);
  });
  it("carries the two-factor switch both ways", () => {
    const d = SettingsForm.fromSettings(settings);
    expect(d.requireTotp).toBe(false);
    expect(SettingsForm.toPatch({ ...d, requireTotp: true }, settings).require_totp).toBe(true);
    expect(SettingsForm.fromSettings({ ...settings, require_totp: true }).requireTotp).toBe(true);
  });
  it("rejects absurd thresholds, escalation lists and caps", () => {
    const d = SettingsForm.fromSettings(settings);
    d.policy.ban_at = "5"; // below throttle
    d.policy.warn_at = "-1";
    d.escalation = "1, abc";
    d.testCap = "-1";
    d.limits.max_output_tokens = "9".repeat(30);
    const e = SettingsForm.validate(d);
    expect(e.ban_at).toBeDefined();
    expect(e.warn_at).toBeDefined();
    expect(e.escalation).toBeDefined();
    expect(e.testCap).toBeDefined();
    expect(e["limits.max_output_tokens"]).toBeDefined();
    d.escalation = "";
    expect(SettingsForm.validate(d).escalation).toBeDefined();
    d.escalation = Array(11).fill("1").join(",");
    expect(SettingsForm.validate(d).escalation).toBeDefined();
  });
});

describe("UserForm.passwordProblem", () => {
  it("enforces 12 to 256 characters", () => {
    expect(UserForm.passwordProblem("short")).not.toBeNull();
    expect(UserForm.passwordProblem("x".repeat(12))).toBeNull();
    expect(UserForm.passwordProblem("x".repeat(256))).toBeNull();
    expect(UserForm.passwordProblem("x".repeat(257))).not.toBeNull();
    expect(UserForm.passwordProblem("")).not.toBeNull();
  });
});
