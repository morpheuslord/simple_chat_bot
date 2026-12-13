import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Admin, Permissions } from "../api/types";
import { Access } from "../lib/access";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { AdminsPage } from "./Admins";

const none = Access.none.permissions;
const me = sampleUser("owner", { id: "me", email: "me@example.com" });
const owner2 = sampleUser("owner", { id: "o2", email: "second-owner@example.com" });
const editor = sampleUser("editor", { id: "ed", email: "editor@example.com", totp_enrolled: false });
const viewer = sampleUser("viewer", { id: "vi", email: "viewer@example.com", is_active: false });
const custom = (id: string, p: Partial<Permissions>, extra: Partial<Admin> = {}) => sampleUser("custom", { id, email: `${id}@example.com`, permissions: { ...none, ...p }, ...extra });
const err = (status: number, code: string, message: string, fields?: { path: string; message: string }[]) => json(status, { error: { code, message, fields }, request_id: `req-${status}` });

/** Fake backend for the page: who is signed in, who is listed, plus per-test answers for writes. */
function backend(signedIn: Admin, users: Admin[], writes: Route = () => undefined): Route {
  return (m, p, body) => {
    if (p === "/auth/me") return json(200, { admin: signedIn, csrf_token: "c" });
    if (p === "/admins" && m === "GET") return json(200, { items: users, next_cursor: null });
    return writes(m, p, body);
  };
}

async function openRow(user: ReturnType<typeof userEvent.setup>, label: RegExp) {
  await user.click(await screen.findByRole("button", { name: label }));
  return screen.getByRole("dialog");
}

describe("Users page: list", () => {
  it("shows each user's role, status, two-factor state and marks you", async () => {
    renderWithApi(<AdminsPage />, backend(me, [me, editor, viewer, custom("cu", { bots: "view" })]));
    const row = (email: string) => screen.getByText(email).closest("tr")!;
    await screen.findByText("editor@example.com");
    expect(screen.getByRole("heading", { name: "Users" })).toBeInTheDocument();
    expect(within(row("me@example.com")).getByText("You")).toBeInTheDocument();
    expect(within(row("me@example.com")).getByText("Owner")).toBeInTheDocument();
    expect(within(row("editor@example.com")).getByText("Not set up")).toBeInTheDocument();
    expect(within(row("viewer@example.com")).getByText("Switched off")).toBeInTheDocument();
    expect(within(row("cu@example.com")).getByText("Custom")).toBeInTheDocument();
  });

  it("says the rules up front", async () => {
    renderWithApi(<AdminsPage />, backend(me, [me]));
    expect(await screen.findByText(/Nobody can change their own role, access or status/)).toBeInTheDocument();
    expect(screen.getByText(/at least one active owner/)).toBeInTheDocument();
    expect(screen.getByText(/signs them out everywhere/)).toBeInTheDocument();
    expect(screen.getByText(/Only owners can add or manage owners/)).toBeInTheDocument();
  });

  it("renders hostile emails as plain text", async () => {
    const evil = custom("x", {}, { email: "<img src=x onerror=alert(1)>@evil.io" });
    const { container } = renderWithApi(<AdminsPage />, backend(me, [me, evil]));
    expect(await screen.findByText("<img src=x onerror=alert(1)>@evil.io")).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect(document.querySelector("img")).toBeNull();
  });

  it("shows a server failure and an empty list without crashing", async () => {
    const { unmount } = renderWithApi(<AdminsPage />, (_m, p) => (p === "/auth/me" ? json(200, { admin: me, csrf_token: "c" }) : err(500, "internal", "Something broke.")));
    expect(await screen.findByText("Something broke.")).toBeInTheDocument();
    unmount();
    renderWithApi(<AdminsPage />, backend(me, []));
    expect(await screen.findByText(/No users to show\./)).toBeInTheDocument();
  });

  it("is read-only for users:view", async () => {
    const reader = custom("reader", { users: "view" });
    renderWithApi(<AdminsPage />, backend(reader, [me, editor, reader]));
    await screen.findByText("editor@example.com");
    expect(screen.queryByRole("button", { name: "Add user" })).toBeNull();
    expect(screen.getByText(/View only\./)).toBeInTheDocument();
    expect(screen.queryAllByRole("button", { name: /^Edit / })).toHaveLength(0);
    const user = userEvent.setup();
    const dialog = await openRow(user, /View editor@example.com/);
    expect(within(dialog).getByText("You can see users but not change them.")).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: /Save/ })).toBeNull();
    expect(within(dialog).getAllByRole("radio").every((r) => r.hasAttribute("disabled") || r.getAttribute("aria-checked") === "true")).toBe(true);
  });
});

describe("Users page: add", () => {
  it("adds a viewer by default with the right payload", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<AdminsPage />, backend(me, [me], (m, p) => (m === "POST" && p === "/admins" ? json(201, sampleUser("viewer", { id: "n", email: "new@example.com" })) : undefined)));
    await user.click(await screen.findByRole("button", { name: "Add user" }));
    const dialog = screen.getByRole("dialog", { name: "Add user" });
    const submit = within(dialog).getByRole("button", { name: "Add user" });
    expect(submit).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Viewer" })).toHaveAttribute("aria-checked", "true");
    expect(within(dialog).getByRole("radio", { name: "Bots: View" })).toBeChecked();
    expect(within(dialog).getByRole("radio", { name: "Users: No access" })).toBeChecked();
    await user.type(within(dialog).getByLabelText("Email"), "  New@Example.com ");
    await user.type(within(dialog).getByLabelText("Password"), "short");
    expect(within(dialog).getByText("At least 12 characters.")).toBeInTheDocument();
    expect(submit).toBeDisabled();
    await user.type(within(dialog).getByLabelText("Password"), "-enough-now");
    await user.click(submit);
    await screen.findByText(/Added New@Example.com/);
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ email: "New@Example.com", password: "short-enough-now", role: "viewer" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("switches to custom when a cell changes and sends the full map", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<AdminsPage />, backend(me, [me], (m) => (m === "POST" ? json(201, me) : undefined)));
    await user.click(await screen.findByRole("button", { name: "Add user" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("radio", { name: "Editor" }));
    expect(within(dialog).getByRole("radio", { name: "Providers & pricing: View" })).toBeChecked();
    await user.click(within(dialog).getByRole("radio", { name: "Settings: View" }));
    expect(within(dialog).getByRole("radio", { name: "Custom" })).toHaveAttribute("aria-checked", "true");
    await user.type(within(dialog).getByLabelText("Email"), "c@example.com");
    await user.type(within(dialog).getByLabelText("Password"), "a-long-password");
    await user.click(within(dialog).getByRole("button", { name: "Add user" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ email: "c@example.com", password: "a-long-password", role: "custom", permissions: { ...Access.presets.editor, settings: "view" } });
  });

  it.each([
    [409, "conflict", "An admin with this email already exists.", undefined],
    [422, "validation_error", "The request is not valid.", [{ path: "body.permissions.bots", message: "Input should be 'none', 'view' or 'edit'" }]],
    [403, "forbidden", "You cannot give more access than you have.", undefined],
  ])("shows a %i from the server inside the drawer", async (status, code, message, fields) => {
    const user = userEvent.setup();
    renderWithApi(<AdminsPage />, backend(me, [me], (m) => (m === "POST" ? err(status, code, message, fields) : undefined)));
    await user.click(await screen.findByRole("button", { name: "Add user" }));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("Email"), "dup@example.com");
    await user.type(within(dialog).getByLabelText("Password"), "a-long-password");
    await user.click(within(dialog).getByRole("button", { name: "Add user" }));
    expect(await within(dialog).findByText(message)).toBeInTheDocument();
    if (fields) expect(within(dialog).getByText("body.permissions.bots")).toBeInTheDocument();
    expect(within(dialog).getByText(`req-${status}`)).toBeInTheDocument();
  });

  it.each(["", "no-at-sign", "a b@c.de", "x@y"])("refuses the email %j before sending", async (email) => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<AdminsPage />, backend(me, [me]));
    await user.click(await screen.findByRole("button", { name: "Add user" }));
    const dialog = screen.getByRole("dialog");
    if (email) await user.type(within(dialog).getByLabelText("Email"), email);
    await user.type(within(dialog).getByLabelText("Password"), "a-long-password");
    expect(within(dialog).getByRole("button", { name: "Add user" })).toBeDisabled();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("keeps a non-owner manager within their own access", async () => {
    const user = userEvent.setup();
    const manager = custom("mgr", { users: "edit", bots: "edit", requests: "view" });
    renderWithApi(<AdminsPage />, backend(manager, [me, manager]));
    await user.click(await screen.findByRole("button", { name: "Add user" }));
    const dialog = screen.getByRole("dialog");
    // The viewer preset is more than this manager has, so the form starts from nothing.
    expect(within(dialog).getByRole("radio", { name: "Custom" })).toHaveAttribute("aria-checked", "true");
    expect(within(dialog).getByRole("radio", { name: "Owner" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Editor" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Viewer" })).toBeDisabled();
    expect(within(dialog).getByText(/Only an owner can make someone an owner/)).toBeInTheDocument();
    expect(within(dialog).getByRole("radio", { name: "Bots: Edit" })).toBeEnabled();
    expect(within(dialog).getByRole("radio", { name: "Requests: Edit" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Settings: View" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Users: Edit" })).toBeEnabled();
  });
});

describe("Users page: edit", () => {
  it("locks your own row and points to Your account", async () => {
    const user = userEvent.setup();
    renderWithApi(<AdminsPage />, backend(me, [me, owner2]));
    const dialog = await openRow(user, /View me@example.com/);
    expect(within(dialog).getByText(/This is your account/)).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: /Save/ })).toBeNull();
    expect(within(dialog).queryByRole("button", { name: "Delete user" })).toBeNull();
    expect(within(dialog).getByRole("switch", { name: "Can sign in" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Editor" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Bots: View" })).toBeDisabled();
  });

  it("changes a role, warns that it signs them out, and sends only the role", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<AdminsPage />, backend(me, [me, editor], (m, p) => (m === "PATCH" && p === "/admins/ed" ? json(200, { ...editor, role: "viewer" }) : undefined)));
    const dialog = await openRow(user, /Edit editor@example.com/);
    const save = within(dialog).getByRole("button", { name: "Save changes" });
    expect(save).toBeDisabled(); // nothing changed yet
    await user.click(within(dialog).getByRole("radio", { name: "Viewer" }));
    expect(within(dialog).getByText(/Saving signs editor@example.com out everywhere/)).toBeInTheDocument();
    await user.click(save);
    expect(await screen.findByText(/editor@example.com was signed out/)).toBeInTheDocument();
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ role: "viewer" });
  });

  it("switches a user off, sets a password and resets two-factor", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(
      <AdminsPage />,
      backend(me, [me, editor], (m, p) => (m === "PATCH" ? json(200, editor) : m === "POST" && p === "/admins/ed/reset-totp" ? new Response(null, { status: 204 }) : undefined)),
    );
    let dialog = await openRow(user, /Edit editor@example.com/);
    await user.click(within(dialog).getByRole("switch", { name: "Can sign in" }));
    await user.type(within(dialog).getByLabelText("New password"), "tiny");
    expect(within(dialog).getByRole("button", { name: "Save changes" })).toBeDisabled();
    await user.type(within(dialog).getByLabelText("New password"), "-but-long-enough");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await screen.findByText(/was signed out/);
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ is_active: false, password: "tiny-but-long-enough" });

    dialog = await openRow(user, /Edit editor@example.com/);
    await user.click(within(dialog).getByRole("button", { name: "Reset two-factor" }));
    await user.click(within(dialog).getByRole("button", { name: "Confirm reset" }));
    expect(await screen.findByText(/Two-factor reset for editor@example.com/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST" && c.path === "/admins/ed/reset-totp")).toBe(true);
  });

  it("protects the last active owner even when the list looks odd", async () => {
    // Absurd but possible with stale data: the list says you are switched off, so the other owner is the last active one.
    const user = userEvent.setup();
    renderWithApi(<AdminsPage />, backend(me, [{ ...me, is_active: false }, owner2]));
    const dialog = await openRow(user, /Edit second-owner@example.com/);
    expect(within(dialog).getByText(/This is the only active owner/)).toBeInTheDocument();
    expect(within(dialog).getByRole("radio", { name: "Editor" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Bots: View" })).toBeDisabled();
    expect(within(dialog).getByRole("switch", { name: "Can sign in" })).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: "Delete user" })).toBeDisabled();
    expect(within(dialog).getAllByText("There must always be at least one active owner.").length).toBeGreaterThan(0);
  });

  it("lets a non-owner manage only people with no more access", async () => {
    const user = userEvent.setup();
    const manager = custom("mgr", { users: "edit", bots: "edit", knowledge: "edit" });
    const lower = custom("low", { bots: "view" });
    renderWithApi(<AdminsPage />, backend(manager, [me, editor, manager, lower]));
    expect(await screen.findByRole("button", { name: "View me@example.com" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "View editor@example.com" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "View mgr@example.com" })).toBeInTheDocument();
    let dialog = await openRow(user, /View me@example.com/);
    expect(within(dialog).getByText("Only an owner can manage another owner.")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    dialog = await openRow(user, /View editor@example.com/);
    expect(within(dialog).getByText("You cannot manage a user with more access than you.")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    dialog = await openRow(user, /Edit low@example.com/);
    expect(within(dialog).getByRole("radio", { name: "Knowledge: Edit" })).toBeEnabled();
    expect(within(dialog).getByRole("radio", { name: "Cost analysis: View" })).toBeDisabled();
  });

  it("shows the server's refusal and re-reads your access", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<AdminsPage />, backend(me, [me, editor], (m) => (m === "PATCH" ? err(403, "forbidden", "You cannot manage a user with more access than you.") : undefined)));
    const dialog = await openRow(user, /Edit editor@example.com/);
    await user.click(within(dialog).getByRole("radio", { name: "Viewer" }));
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText("You cannot manage a user with more access than you.")).toBeInTheDocument();
    await waitFor(() => expect(calls.filter((c) => c.path === "/auth/me").length).toBe(2));
  });

  it("shows a 409 when the server finds a rule the page could not see", async () => {
    const user = userEvent.setup();
    renderWithApi(<AdminsPage />, backend(me, [me, owner2], (m) => (m === "PATCH" ? err(409, "conflict", "There must always be at least one active owner.") : undefined)));
    const dialog = await openRow(user, /Edit second-owner@example.com/);
    await user.click(within(dialog).getByRole("switch", { name: "Can sign in" }));
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText("There must always be at least one active owner.")).toBeInTheDocument();
  });
});

describe("Users page: delete", () => {
  it("asks first, then deletes", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<AdminsPage />, backend(me, [me, editor], (m) => (m === "DELETE" ? new Response(null, { status: 204 }) : undefined)));
    const drawer = await openRow(user, /Edit editor@example.com/);
    await user.click(within(drawer).getByRole("button", { name: "Delete user" }));
    const modal = screen.getByRole("dialog", { name: "Delete user" });
    expect(within(modal).getByText(/cannot be undone/)).toBeInTheDocument();
    expect(screen.getAllByRole("dialog")).toHaveLength(1); // the drawer closed
    await user.click(within(modal).getByRole("button", { name: "Cancel" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);

    await user.click(within(await openRow(user, /Edit editor@example.com/)).getByRole("button", { name: "Delete user" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete user" }));
    expect(await screen.findByText("Deleted editor@example.com.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "DELETE")!.path).toBe("/admins/ed");
  });

  it("keeps the dialog open with the server's message on failure", async () => {
    const user = userEvent.setup();
    renderWithApi(<AdminsPage />, backend(me, [me, editor], (m) => (m === "DELETE" ? err(404, "not_found", "Admin not found.") : undefined)));
    await user.click(within(await openRow(user, /Edit editor@example.com/)).getByRole("button", { name: "Delete user" }));
    const modal = screen.getByRole("dialog");
    await user.click(within(modal).getByRole("button", { name: "Delete user" }));
    expect(await within(modal).findByText("Admin not found.")).toBeInTheDocument();
  });
});
