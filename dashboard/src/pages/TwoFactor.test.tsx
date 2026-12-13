import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Admin } from "../api/types";
import { App } from "../app/App";
import { UserForm } from "../lib/access";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { AccountPage } from "./Account";
import { AdminsPage } from "./Admins";

const overview = { range: "24h", series: [], totals: { messages: 0, answered: 0, deflected: 0, blocked: 0, verifications: 0 }, spend: { today_usd: "0", per_bot: [] }, pending: { held_items: 0, permanent_review: 0, failed_sources: 0 } };
const unauth = json(401, { error: { code: "unauthenticated", message: "Sign in" }, request_id: "r" });
const setup = { secret: "JBSWY3DPEHPK3PXP", otpauth_uri: "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP" };
const err = (status: number, code: string, message: string) => json(status, { error: { code, message }, request_id: `req-${status}` });
const lax = sampleUser("owner", { id: "me", email: "me@example.com", totp_enrolled: false });

/** Signed out at first; the login answers `status`, then the given routes take over. */
function loginRoute(status: string, more: Route = () => undefined): Route {
  return (m, p, body) => {
    if (p === "/auth/me") return unauth;
    if (p === "/auth/login") return json(200, { status, csrf_token: "p" });
    if (p === "/auth/totp/setup") return json(200, setup);
    if (p === "/overview") return json(200, overview);
    return more(m, p, body);
  };
}

async function passwordStep(user: ReturnType<typeof userEvent.setup>) {
  await user.type(await screen.findByLabelText("Email"), "me@example.com");
  await user.type(screen.getByLabelText("Password"), "right-password");
  await user.click(screen.getByRole("button", { name: "Continue" }));
}

describe("Login: optional two-factor", () => {
  it("offers setup with a Skip for now button that signs in", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<App />, loginRoute("totp_setup_offered", (_m, p) => (p === "/auth/totp/skip" ? json(200, { admin: lax, csrf_token: "s" }) : undefined)));
    await passwordStep(user);
    expect(await screen.findByRole("img", { name: "QR code to scan with your authenticator app" })).toBeInTheDocument();
    expect(screen.getByText(/skip this for now/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Skip for now" }));
    expect(await screen.findByText(/Two-factor sign-in is off for your account/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/auth/totp/skip")?.method).toBe("POST");
  });

  it("shows no skip button when two-factor is required", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, loginRoute("totp_setup_required"));
    await passwordStep(user);
    expect(await screen.findByRole("img", { name: "QR code to scan with your authenticator app" })).toBeInTheDocument();
    expect(screen.getByText(/required for your account/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Skip for now" })).toBeNull();
  });

  it("drops the skip button when the server refuses it, and setup still works", async () => {
    const user = userEvent.setup();
    const route = loginRoute("totp_setup_offered", (_m, p) => {
      if (p === "/auth/totp/skip") return err(403, "totp_required", "Two-factor sign-in is required for this account. Set it up first.");
      if (p === "/auth/totp/verify") return json(200, { admin: { ...lax, totp_enrolled: true }, csrf_token: "s" });
      return undefined;
    });
    renderWithApi(<App />, route);
    await passwordStep(user);
    await user.click(await screen.findByRole("button", { name: "Skip for now" }));
    expect(await screen.findByText(/required for this account/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Skip for now" })).toBeNull();
    // A 403 here is about two-factor, not lost access: still on the login form.
    expect(screen.getByLabelText("6-digit code")).toBeInTheDocument();
    await user.type(screen.getByLabelText("6-digit code"), "123456");
    await user.click(screen.getByRole("button", { name: "Verify" }));
    await waitFor(() => expect(screen.queryByLabelText("6-digit code")).toBeNull());
  });

  it("an expired pending login on skip says so and goes back to the password step", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, loginRoute("totp_setup_offered", (_m, p) => (p === "/auth/totp/skip" ? err(401, "unauthenticated", "Sign in required.") : undefined)));
    await passwordStep(user);
    await user.click(await screen.findByRole("button", { name: "Skip for now" }));
    expect(await screen.findByText("This sign-in took too long, so it was cancelled.")).toBeInTheDocument();
    expect(screen.getByText("Enter your email and password again.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "QR code to scan with your authenticator app" })).toBeNull();
  });
});

describe("Shell: two-factor banners", () => {
  const signedIn = (admin: Admin): Route => (_m, p) => {
    if (p === "/auth/me") return json(200, { admin, csrf_token: "c" });
    if (p === "/overview") return json(200, overview);
    return undefined;
  };

  it("nudges a user without two-factor, and the nudge can be dismissed", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedIn(lax));
    const banner = (await screen.findByText(/Two-factor sign-in is off for your account/)).closest(".banner")!;
    expect(within(banner as HTMLElement).getByRole("link", { name: "Set it up" })).toHaveAttribute("href", "/account");
    await user.click(within(banner as HTMLElement).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(/Two-factor sign-in is off/)).toBeNull();
  });

  it("warns without a dismiss button when it is required but not set up", async () => {
    renderWithApi(<App />, signedIn({ ...lax, totp_enforced: true }));
    const banner = (await screen.findByText(/required for your account/)).closest(".banner") as HTMLElement;
    expect(within(banner).queryByRole("button", { name: "Dismiss" })).toBeNull();
  });

  it("says nothing once two-factor is set up", async () => {
    renderWithApi(<App />, signedIn(sampleUser("owner", { id: "me", email: "me@example.com" })));
    await screen.findAllByText("me@example.com");
    expect(screen.queryByText(/Two-factor sign-in is (off|required)/)).toBeNull();
  });
});

describe("Your account: two-factor", () => {
  function account(me: Admin, writes: Route = () => undefined): Route {
    return (m, p, body) => (p === "/auth/me" ? json(200, { admin: me, csrf_token: "c" }) : writes(m, p, body));
  }

  it("sets up two-factor with a code and refreshes the account", async () => {
    const user = userEvent.setup();
    let enrolled = false;
    const { calls } = renderWithApi(<AccountPage />, (_m, p, body) => {
      if (p === "/auth/me") return json(200, { admin: { ...lax, totp_enrolled: enrolled }, csrf_token: "c" });
      if (p === "/auth/totp/enrol") return json(200, setup);
      if (p === "/auth/totp/enrol/confirm") {
        if ((body as { code: string }).code !== "654321") return err(401, "invalid_code", "That code is not valid.");
        enrolled = true;
        return json(200, { admin: { ...lax, totp_enrolled: true }, csrf_token: "c" });
      }
      return undefined;
    });
    await user.click(await screen.findByRole("button", { name: "Set up two-factor" }));
    expect(await screen.findByText(setup.secret)).toBeInTheDocument();
    const code = screen.getByLabelText("6-digit code");
    await user.type(code, "111111");
    await user.click(screen.getByRole("button", { name: "Turn on two-factor" }));
    expect(await screen.findByText("That code did not work.")).toBeInTheDocument();
    expect(code).toHaveValue("");
    await user.type(code, "65x4321");
    await user.click(screen.getByRole("button", { name: "Turn on two-factor" }));
    expect(await screen.findByRole("button", { name: "Turn off two-factor" })).toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/auth/totp/enrol/confirm").map((c) => c.body)).toEqual([{ code: "111111" }, { code: "654321" }]);
  });

  it("cancel throws the half-finished setup away", async () => {
    const user = userEvent.setup();
    renderWithApi(<AccountPage />, account(lax, (_m, p) => (p === "/auth/totp/enrol" ? json(200, setup) : undefined)));
    await user.click(await screen.findByRole("button", { name: "Set up two-factor" }));
    await user.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(screen.queryByText(setup.secret)).toBeNull();
    expect(screen.getByRole("button", { name: "Set up two-factor" })).toBeInTheDocument();
  });

  it("turns two-factor off with a current code", async () => {
    const user = userEvent.setup();
    let enrolled = true;
    const { calls } = renderWithApi(<AccountPage />, (_m, p) => {
      if (p === "/auth/me") return json(200, { admin: { ...lax, totp_enrolled: enrolled }, csrf_token: "c" });
      if (p === "/auth/totp/disable") {
        enrolled = false;
        return json(200, { admin: { ...lax }, csrf_token: "c" });
      }
      return undefined;
    });
    const off = await screen.findByRole("button", { name: "Turn off two-factor" });
    expect(off).toBeDisabled();
    await user.type(screen.getByLabelText("6-digit code"), "123456");
    await user.click(off);
    expect(await screen.findByRole("button", { name: "Set up two-factor" })).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/auth/totp/disable")?.body).toEqual({ code: "123456" });
  });

  it("offers no way to turn it off when it is required", async () => {
    renderWithApi(<AccountPage />, account({ ...lax, totp_enrolled: true, totp_enforced: true }));
    expect(await screen.findByText(/cannot be turned off here/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Turn off two-factor" })).toBeNull();
  });

  it("shows a refused turn-off from the server", async () => {
    const user = userEvent.setup();
    renderWithApi(<AccountPage />, account({ ...lax, totp_enrolled: true }, (_m, p) => (p === "/auth/totp/disable" ? err(403, "totp_required", "Two-factor sign-in is required for your account, so it cannot be turned off.") : undefined)));
    await user.type(await screen.findByLabelText("6-digit code"), "123456");
    await user.click(screen.getByRole("button", { name: "Turn off two-factor" }));
    expect(await screen.findByText(/so it cannot be turned off/)).toBeInTheDocument();
  });
});

describe("Users page: requiring two-factor", () => {
  const me = sampleUser("owner", { id: "me", email: "me@example.com" });
  const loose = sampleUser("viewer", { id: "vi", email: "viewer@example.com", totp_enrolled: false });
  const strict = sampleUser("editor", { id: "ed", email: "editor@example.com", totp_required: true, totp_enforced: true });
  const backend = (writes: Route = () => undefined): Route => (m, p, body) => {
    if (p === "/auth/me") return json(200, { admin: me, csrf_token: "c" });
    if (p === "/admins" && m === "GET") return json(200, { items: [me, loose, strict], next_cursor: null });
    return writes(m, p, body);
  };

  it("lists whether two-factor is required", async () => {
    renderWithApi(<AdminsPage />, backend());
    const row = async (email: string) => within((await screen.findByText(email)).closest("tr")!);
    expect((await row("editor@example.com")).getByText("required")).toBeInTheDocument();
    expect((await row("viewer@example.com")).getByText("optional")).toBeInTheDocument();
  });

  it("requiring it of someone without it warns that they are signed out, and sends only that field", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<AdminsPage />, backend((m, p) => (m === "PATCH" && p === "/admins/vi" ? json(200, { ...loose, totp_required: true, totp_enforced: true }) : undefined)));
    await user.click(await screen.findByRole("button", { name: /Edit viewer@example.com/ }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("switch", { name: /Require two-factor sign-in/ }));
    expect(within(dialog).getByText(/Saving signs viewer@example.com out everywhere/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ totp_required: true }));
  });

  it("adds a user with two-factor required", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<AdminsPage />, backend((m, p) => (m === "POST" && p === "/admins" ? json(201, { ...loose, id: "new" }) : undefined)));
    await user.click(await screen.findByRole("button", { name: "Add user" }));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("Email"), "new@example.com");
    await user.type(within(dialog).getByLabelText("Password"), "a-long-enough-password");
    await user.click(within(dialog).getByRole("switch", { name: /Require two-factor sign-in/ }));
    await user.click(within(dialog).getByRole("button", { name: "Add user" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ email: "new@example.com", totp_required: true }));
    expect(await screen.findByText(/must set up two-factor/)).toBeInTheDocument();
  });

  it("the switch is locked on your own account", async () => {
    const user = userEvent.setup();
    renderWithApi(<AdminsPage />, backend());
    await user.click(await screen.findByRole("button", { name: /View me@example.com/ }));
    expect(within(screen.getByRole("dialog")).getByRole("switch", { name: /Require two-factor sign-in/ })).toBeDisabled();
  });
});

describe("UserForm: two-factor requirement", () => {
  const loose = sampleUser("viewer", { totp_enrolled: false });
  it("round-trips the flag and only sends a change", () => {
    const d = UserForm.fromUser(loose);
    expect(d.totpRequired).toBe(false);
    expect(UserForm.toPatch(d, loose)).toEqual({});
    expect(UserForm.toPatch({ ...d, totpRequired: true }, loose)).toEqual({ totp_required: true });
    expect(UserForm.toCreate({ ...UserForm.blank(), email: "a@b.co", password: "x".repeat(12) })).not.toHaveProperty("totp_required");
    expect(UserForm.toCreate({ ...UserForm.blank(), email: "a@b.co", password: "x".repeat(12), totpRequired: true }).totp_required).toBe(true);
  });
  it("only requiring it of someone without two-factor ends their sessions", () => {
    expect(UserForm.endsSessions({ totp_required: true }, loose)).toBe(true);
    expect(UserForm.endsSessions({ totp_required: true }, { ...loose, totp_enrolled: true })).toBe(false);
    expect(UserForm.endsSessions({ totp_required: false }, loose)).toBe(false);
    expect(UserForm.endsSessions({ totp_required: true })).toBe(false);
  });
});
