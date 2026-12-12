import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Admin } from "../api/types";
import { ApiError } from "../api/client";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { AccountPage, accountProblem } from "./Account";

const err = (status: number, code: string, message: string, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify({ error: { code, message }, request_id: `req-${status}` }), { status, headers: { "Content-Type": "application/json", ...headers } });
const me = sampleUser("owner", { id: "me", email: "me@example.com" });

function backend(admin: Admin, writes: Route = () => undefined, left = 0): Route {
  return (m, p, body) => (p === "/auth/me" ? json(200, { admin, csrf_token: "c", recovery_codes_left: left }) : writes(m, p, body));
}

async function fillPassword(user: ReturnType<typeof userEvent.setup>, current = "old-password-123") {
  await user.type(await screen.findByLabelText("Current password"), current);
  await user.type(screen.getByLabelText("New password"), "a-brand-new-password");
  await user.type(screen.getByLabelText("Repeat new password"), "a-brand-new-password");
}

describe("Your account: password", () => {
  it("changes the password and clears the fields", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<AccountPage />, backend(me, (m, p) => (m === "POST" && p === "/auth/password" ? new Response(null, { status: 204 }) : undefined)));
    await fillPassword(user);
    expect(screen.getByLabelText("New password")).toHaveAttribute("autocomplete", "new-password");
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText(/Password changed/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/auth/password")?.body).toEqual({ current_password: "old-password-123", new_password: "a-brand-new-password" });
    expect(screen.getByLabelText("Current password")).toHaveValue("");
  });

  it("a wrong current password is marked on its field and does not sign you out", async () => {
    const user = userEvent.setup();
    renderWithApi(<AccountPage />, backend(me, (_m, p) => (p === "/auth/password" ? err(401, "invalid_credentials", "Wrong email or password.") : undefined)));
    await fillPassword(user, "not-my-password");
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("That is not your current password.")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Your current password is not right.");
    expect(screen.getByLabelText("Current password")).toHaveAttribute("aria-invalid", "true");
    // Still signed in: the two-factor section only shows with a session.
    expect(screen.getByRole("heading", { name: "Two-factor sign-in" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Current password"), "x");
    expect(screen.queryByText("That is not your current password.")).toBeNull();
  });

  it("throttled password checks say when to try again and hold the button", async () => {
    const user = userEvent.setup();
    renderWithApi(<AccountPage />, backend(me, (_m, p) => (p === "/auth/password" ? err(429, "rate_limited", "Too many attempts. Try again later.", { "Retry-After": "30" }) : undefined)));
    await fillPassword(user);
    await user.click(screen.getByRole("button", { name: "Change password" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Too many wrong passwords, so password changes are locked for now.");
    expect(alert).toHaveTextContent("Try again in 30 seconds.");
    await user.type(screen.getByLabelText("Current password"), "old-password-123");
    expect(screen.getByRole("button", { name: "Change password" })).toBeDisabled();
  });

  it("refuses a new password that is the current one", async () => {
    const user = userEvent.setup();
    renderWithApi(<AccountPage />, backend(me));
    await user.type(await screen.findByLabelText("Current password"), "same-password-123");
    await user.type(screen.getByLabelText("New password"), "same-password-123");
    expect(screen.getByText("Choose a password different from your current one.")).toBeInTheDocument();
  });
});

describe("Your account: two-factor status", () => {
  it("shows how many recovery codes are left", async () => {
    renderWithApi(<AccountPage />, backend(me, () => undefined, 3));
    expect(await screen.findByText(/3 recovery codes left\./)).toBeInTheDocument();
    expect(screen.getByText("On")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Access and security" })).toHaveAttribute("href", "/security");
  });

  it("says when no recovery codes were made", async () => {
    renderWithApi(<AccountPage />, backend(me));
    expect(await screen.findByText(/No recovery codes yet\./)).toBeInTheDocument();
  });

  it("throttled code checks say when to try again", async () => {
    const user = userEvent.setup();
    const lax = { ...me, totp_enrolled: true, totp_enforced: false };
    renderWithApi(<AccountPage />, backend(lax, (_m, p) => (p === "/auth/totp/disable" ? err(429, "rate_limited", "Too many attempts.", { "Retry-After": "120" }) : undefined)));
    await user.type(await screen.findByLabelText("6-digit code"), "123456");
    await user.click(screen.getByRole("button", { name: "Turn off two-factor" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Too many wrong codes, so two-factor changes are locked for now."));
    expect(screen.getByRole("alert")).toHaveTextContent(/Try again in 2 minutes, at /);
  });
});

describe("accountProblem", () => {
  it("maps known failures and leaves the rest to the generic note", () => {
    expect(accountProblem(new ApiError(0, "network_error", null), "password")?.title).toBe("Cannot reach the console's server.");
    expect(accountProblem(new ApiError(401, "invalid_code", null), "code")?.title).toBe("That code did not work.");
    expect(accountProblem(new ApiError(403, "totp_required", null, "Required."), "code")).toBeNull();
    expect(accountProblem(null, "code")).toBeNull();
  });
});
