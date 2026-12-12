import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { App } from "../app/App";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { RecoveryCode, signInProblem, tryAgain, waitLength } from "./Login";

const overview = { range: "24h", series: [], totals: { messages: 0, answered: 0, deflected: 0, blocked: 0, verifications: 0 }, spend: { today_usd: "0", per_bot: [] }, pending: { held_items: 0, permanent_review: 0, failed_sources: 0 } };
const unauth = json(401, { error: { code: "unauthenticated", message: "Sign in required." }, request_id: "r" });
const err = (status: number, code: string, message: string, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify({ error: { code, message }, request_id: `req-${status}` }), { status, headers: { "Content-Type": "application/json", ...headers } });
const me = sampleUser("owner", { id: "me", email: "me@example.com" });

/** Signed out; `more` answers the sign-in calls. */
function signedOut(more: Route): Route {
  return (m, p, body) => {
    if (p === "/auth/me") return unauth.clone();
    if (p === "/overview") return json(200, overview);
    return more(m, p, body);
  };
}

async function passwordStep(user: ReturnType<typeof userEvent.setup>, password = "right-password") {
  await user.type(await screen.findByLabelText("Email"), "me@example.com");
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Continue" }));
}

const totpLogin: Route = (_m, p) => (p === "/auth/login" ? json(200, { status: "totp_required", csrf_token: "p" }) : undefined);

describe("Login page", () => {
  it("shows the brand lockup, the console address under the heading and labelled fields", async () => {
    renderWithApi(<App />, signedOut(() => undefined), "/login");
    const heading = await screen.findByRole("heading", { level: 1, name: "Sign in to the console" });
    expect(screen.getByText("Simple Chat Bot")).toBeInTheDocument();
    expect(screen.getByText("Answers only from your own sources")).toBeInTheDocument();
    const host = heading.nextElementSibling as HTMLElement;
    expect(host).toHaveClass("login-host");
    expect(host).toHaveTextContent(`Console address: ${window.location.host}`);
    expect(screen.getByLabelText("Email")).toHaveAttribute("autocomplete", "username");
    expect(screen.getByLabelText("Password")).toHaveAttribute("autocomplete", "current-password");
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
  });

  it("says plainly when the email or password is wrong and stays on the form", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedOut((_m, p) => (p === "/auth/login" ? err(401, "invalid_credentials", "Wrong email or password.") : undefined)), "/login");
    await passwordStep(user, "wrong-password");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Wrong email or password.");
    expect(alert).toHaveTextContent(/Several wrong tries lock sign-in/);
    expect(screen.getByLabelText("Email")).toHaveValue("me@example.com");
  });

  it("a locked account says when to try again and holds the button", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedOut((_m, p) => (p === "/auth/login" ? err(429, "rate_limited", "Too many attempts. Try again later.", { "Retry-After": "900" }) : undefined)), "/login");
    await passwordStep(user);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Too many wrong tries, so sign-in is locked for now.");
    expect(alert).toHaveTextContent(/Try again in 15 minutes, at /);
    await user.type(screen.getByLabelText("Password"), "again");
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
  });

  it("says when the server cannot be reached", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedOut((_m, p) => {
      if (p === "/auth/login") throw new TypeError("Failed to fetch");
      return undefined;
    }), "/login");
    await passwordStep(user);
    expect(await screen.findByText("Cannot reach the console's server.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
  });

  it("an expired two-factor step goes back to the password with a reason", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedOut((m, p, b) => (p === "/auth/totp/verify" ? err(401, "unauthenticated", "Sign in required.") : totpLogin(m, p, b))), "/login");
    await passwordStep(user);
    const code = await screen.findByLabelText("6-digit code");
    expect(code).toHaveAttribute("autocomplete", "one-time-code");
    expect(code).toHaveAttribute("inputmode", "numeric");
    await user.type(code, "123456");
    await user.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByText("This sign-in took too long, so it was cancelled.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
    expect(screen.queryByLabelText("6-digit code")).toBeNull();
  });

  it("a wrong app code explains the 30-second window", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, signedOut((m, p, b) => (p === "/auth/totp/verify" ? err(401, "invalid_code", "That code is not valid.") : totpLogin(m, p, b))), "/login");
    await passwordStep(user);
    await user.type(await screen.findByLabelText("6-digit code"), "000000");
    await user.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByText("That code did not work.")).toBeInTheDocument();
    expect(screen.getByText(/Codes change every 30 seconds/)).toBeInTheDocument();
    expect(screen.getByLabelText("6-digit code")).toHaveValue("");
  });
});

describe("Login: recovery codes", () => {
  function recovery(left: number, accept = "k7m2-9xqp"): Route {
    return signedOut((m, p, body) => {
      if (p === "/auth/totp/verify") {
        if ((body as { code: string }).code !== accept) return err(401, "invalid_code", "That code is not valid.");
        return json(200, { admin: me, csrf_token: "s", recovery_codes_left: left });
      }
      return totpLogin(m, p, body);
    });
  }

  it("takes a recovery code in the same step, sends it as xxxx-xxxx and says how many are left", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<App />, recovery(7), "/login");
    await passwordStep(user);
    await user.click(await screen.findByRole("button", { name: "Use a recovery code instead" }));
    expect(screen.getByRole("heading", { level: 1, name: "Use a recovery code" })).toBeInTheDocument();
    const field = screen.getByLabelText("Recovery code");
    await user.type(field, "K7M2 9XQP");
    expect(field).toHaveValue("k7m29xqp");
    await user.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByRole("heading", { level: 1, name: "You are signed in" })).toBeInTheDocument();
    expect(screen.getByText(/You have 7 recovery codes left/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/auth/totp/verify")?.body).toEqual({ code: "k7m2-9xqp" });
    await user.click(screen.getByRole("button", { name: "Continue to the console" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "You are signed in" })).toBeNull());
    expect(screen.queryByLabelText("Email")).toBeNull();
  });

  it("after the last code it puts making new codes first", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, recovery(0), "/login");
    await passwordStep(user);
    await user.click(await screen.findByRole("button", { name: "Use a recovery code instead" }));
    await user.type(screen.getByLabelText("Recovery code"), "k7m2-9xqp");
    await user.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByText(/You used your last recovery code/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Make new recovery codes" })).toHaveClass("primary");
    expect(screen.getByText(/Someone who manages users can reset two-factor/)).toBeInTheDocument();
  });

  it("a used or wrong recovery code says so and keeps the recovery field", async () => {
    const user = userEvent.setup();
    renderWithApi(<App />, recovery(3), "/login");
    await passwordStep(user);
    await user.click(await screen.findByRole("button", { name: "Use a recovery code instead" }));
    await user.type(screen.getByLabelText("Recovery code"), "aaaa-bbbb");
    await user.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByText("That recovery code did not work.")).toBeInTheDocument();
    expect(screen.getByLabelText("Recovery code")).toHaveValue("");
    await user.click(screen.getByRole("button", { name: "Use a code from your app instead" }));
    expect(screen.getByLabelText("6-digit code")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("Login helpers", () => {
  it("RecoveryCode cleans, checks and normalises", () => {
    expect(RecoveryCode.clean(" K7M2-9XQP ")).toBe("k7m2-9xqp");
    expect(RecoveryCode.valid("k7m2-9xqp")).toBe(true);
    expect(RecoveryCode.valid("k7m29xqp")).toBe(true);
    expect(RecoveryCode.valid("k7m2-9xq")).toBe(false);
    expect(RecoveryCode.normal("k7m29xqp")).toBe("k7m2-9xqp");
  });

  it("wait times read naturally", () => {
    expect(waitLength(1)).toBe("1 second");
    expect(waitLength(45)).toBe("45 seconds");
    expect(waitLength(900)).toBe("15 minutes");
    expect(tryAgain(null)).toBe("Wait a few minutes, then try again.");
    expect(tryAgain(30)).toBe("Try again in 30 seconds.");
    expect(tryAgain(600, 0)).toMatch(/^Try again in 10 minutes, at .+\.$/);
  });

  it("signInProblem covers the server's answers", () => {
    expect(signInProblem(new ApiError(429, "rate_limited", null, undefined, [], 120), "totp", "app")).toMatchObject({ title: "Too many wrong codes, so this sign-in is locked for now.", lockedFor: 120 });
    expect(signInProblem(new ApiError(503, "http_503", "rq"), "credentials", "app")).toMatchObject({ title: "The console's server is not answering right now.", requestId: "rq" });
    expect(signInProblem(new ApiError(401, "session_expired", null), "totp", "recovery").expired).toBe(true);
    expect(signInProblem(new Error("x"), "credentials", "app").title).toBe("Something went wrong.");
  });
});
