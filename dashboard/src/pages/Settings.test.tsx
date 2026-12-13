import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Settings } from "../api/types";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi } from "../test/render";
import { SettingsForm, SettingsPage } from "./Settings";

/* The graded-ban policy fields on the Settings page. */

const settings: Settings = {
  gateway_policy: {
    score_half_life_minutes: 60,
    warn_at: 10,
    throttle_at: 20,
    ban_at: 35,
    throttle_seconds: 30,
    ban_escalation_hours: [1, 24, 168],
    permanent_flag_after: 3,
    permanent_flag_window_days: 30,
    enforcement: "enforce",
    soft_score_cap: 30,
    hard_points_for_ban: 10,
    medium_events_for_ban: 4,
    signal_window_s: 3600,
    trusted_after_replies: 5,
    trusted_point_factor: 0.5,
  },
  answer_mode: "single_pass",
  test_spend_cap_usd: "1.00",
  require_totp: false,
  defaults: { limits: { max_message_chars: 500, messages_per_session: 10, bot_messages_per_minute: 60, daily_spend_cap_usd: "2.00", history_turns: 4, max_output_tokens: 400, answer_timeout_s: 15 } } as Settings["defaults"],
  environment: { chat_domain: "c", retention_days: 30, turnstile_site_key: "k", turnstile_secret_set: true, master_key_set: true, cloudflare_access_enabled: false },
} as Settings;

describe("SettingsForm graded bans", () => {
  it("round-trips the seven new fields", () => {
    const d = SettingsForm.fromSettings(settings);
    expect(SettingsForm.validate(d)).toEqual({});
    const patch = SettingsForm.toPatch({ ...d, enforcement: "monitor" }, settings).gateway_policy;
    expect(patch).toMatchObject({
      enforcement: "monitor",
      soft_score_cap: 30,
      hard_points_for_ban: 10,
      medium_events_for_ban: 4,
      signal_window_s: 3600,
      trusted_after_replies: 5,
      trusted_point_factor: 0.5,
    });
  });

  it("fills in defaults when the server has not sent the new fields yet", () => {
    const older: Partial<Settings["gateway_policy"]> = { ...settings.gateway_policy };
    delete older.enforcement;
    delete older.soft_score_cap;
    delete older.trusted_point_factor;
    const d = SettingsForm.fromSettings({ ...settings, gateway_policy: older as Settings["gateway_policy"] });
    expect(d.enforcement).toBe("enforce");
    expect(d.policy.soft_score_cap).toBe("30");
    expect(d.policy.trusted_point_factor).toBe("0.5");
    expect(SettingsForm.validate(d)).toEqual({});
  });

  it("rejects a soft cap below the throttle score, a factor above 1 and a short window", () => {
    const d = SettingsForm.fromSettings(settings);
    d.policy.soft_score_cap = "15";
    d.policy.trusted_point_factor = "1.5";
    d.policy.signal_window_s = "30";
    d.policy.medium_events_for_ban = "0";
    const e = SettingsForm.validate(d);
    expect(e.soft_score_cap).toMatch(/throttle score/);
    expect(e.trusted_point_factor).toMatch(/from 0 to 1/);
    expect(e.signal_window_s).toBeDefined();
    expect(e.medium_events_for_ban).toBeDefined();
  });

  it("holds every field to the server's bounds", () => {
    const d = SettingsForm.fromSettings(settings);
    d.policy.ban_at = "1001";
    d.policy.score_half_life_minutes = "10081";
    d.policy.permanent_flag_window_days = "366";
    d.policy.medium_events_for_ban = "101";
    d.escalation = "1, 2, 3, 4, 5, 6, 7";
    d.limits.max_message_chars = "4001";
    d.limits.max_output_tokens = "8";
    d.limits.daily_spend_cap_usd = "2.005";
    const e = SettingsForm.validate(d);
    expect(e.ban_at).toMatch(/from 1 to 1000/);
    expect(e.score_half_life_minutes).toMatch(/from 1 to 10080/);
    expect(e.permanent_flag_window_days).toMatch(/from 1 to 365/);
    expect(e.medium_events_for_ban).toMatch(/from 1 to 100/);
    expect(e.escalation).toMatch(/up to 6/);
    expect(e["limits.max_message_chars"]).toMatch(/from 1 to 4000/);
    expect(e["limits.max_output_tokens"]).toMatch(/from 16 to 16000/);
    expect(e["limits.daily_spend_cap_usd"]).toBeDefined();
    expect(SettingsForm.parseEscalation("1, 8761")).toBeNull();
    expect(SettingsForm.parseEscalation("1, 24, 168, 720, 2160, 8760")).toEqual([1, 24, 168, 720, 2160, 8760]);
  });

  it("lets new bots send no history", () => {
    const d = SettingsForm.fromSettings(settings);
    d.limits.history_turns = "0";
    expect(SettingsForm.validate(d)["limits.history_turns"]).toBeUndefined();
  });

  it("accepts a trust factor of 0 and 1", () => {
    const d = SettingsForm.fromSettings(settings);
    for (const v of ["0", "1", "0.25"]) {
      d.policy.trusted_point_factor = v;
      expect(SettingsForm.validate(d).trusted_point_factor).toBeUndefined();
    }
  });
});

describe("Settings page graded bans", () => {
  it("explains each field and saves monitor mode", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SettingsPage />, (method, p, body) => {
      if (p === "/auth/me") return json(200, { admin: sampleUser("owner"), csrf_token: "c" });
      if (p === "/settings" && method === "GET") return json(200, settings);
      if (p === "/settings" && method === "PATCH") return json(200, { ...settings, ...(body as object) });
      return undefined;
    });
    const mode = await screen.findByLabelText("Enforcement");
    expect(screen.getByRole("option", { name: /Monitor only: record who would be banned without banning anyone/ })).toBeInTheDocument();
    expect(screen.getByLabelText("Soft signal cap")).toHaveValue("30");
    expect(screen.getByText(/can raise a score this far and no further/)).toBeInTheDocument();
    expect(screen.getByLabelText("Hard points needed to ban")).toHaveValue("10");
    expect(screen.getByLabelText("Medium signals needed to ban")).toHaveValue("4");
    expect(screen.getByLabelText("Evidence window (seconds)")).toHaveValue("3600");
    expect(screen.getByLabelText("Good replies before trust")).toHaveValue("5");
    expect(screen.getByLabelText("Trusted point factor")).toHaveValue("0.5");
    expect(screen.getByText(/Hard points always count in full/)).toBeInTheDocument();

    await user.selectOptions(mode, "monitor");
    expect(screen.getByText(/Nobody is banned/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText(/Settings saved/)).toBeInTheDocument();
    const patch = calls.find((c) => c.method === "PATCH")!.body as { gateway_policy: Settings["gateway_policy"] };
    expect(patch.gateway_policy.enforcement).toBe("monitor");
    expect(patch.gateway_policy.trusted_point_factor).toBe(0.5);
  });
});
