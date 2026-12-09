import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Admin, Provider } from "../api/types";
import { ErrorNote } from "../components/ui";
import { ApiError } from "../api/client";
import { json, renderWithApi, type Route } from "../test/render";
import { App } from "./App";
import { ProvidersPage } from "../pages/Providers";
import { SettingsForm } from "../pages/Settings";
import { passwordProblem } from "../pages/Admins";

const admin: Admin = { id: "a1", email: "me@example.com", is_active: true, totp_enrolled: true, created_at: "2026-01-01T00:00:00Z" };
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
    gateway_policy: { score_half_life_minutes: 60, warn_at: 10, throttle_at: 20, ban_at: 35, throttle_seconds: 30, ban_escalation_hours: [1, 24, 168], permanent_flag_after: 3, permanent_flag_window_days: 30 },
    answer_mode: "single_pass" as const,
    test_spend_cap_usd: "1.00",
    defaults: { limits: { max_message_chars: 500, messages_per_session: 10, bot_messages_per_minute: 60, daily_spend_cap_usd: "2.00", history_turns: 4, max_output_tokens: 400, answer_timeout_s: 15 } },
    environment: { chat_domain: "c", retention_days: 30, turnstile_site_key: "k", turnstile_secret_set: true, master_key_set: true, cloudflare_access_enabled: false },
  };
  it("accepts the defaults and round-trips them", () => {
    const d = SettingsForm.fromSettings(settings);
    expect(SettingsForm.validate(d)).toEqual({});
    expect(SettingsForm.toPatch(d, settings).gateway_policy.ban_escalation_hours).toEqual([1, 24, 168]);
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

describe("passwordProblem", () => {
  it("enforces 12 to 256 characters", () => {
    expect(passwordProblem("short")).not.toBeNull();
    expect(passwordProblem("x".repeat(12))).toBeNull();
    expect(passwordProblem("x".repeat(257))).not.toBeNull();
    expect(passwordProblem("")).not.toBeNull();
  });
});
