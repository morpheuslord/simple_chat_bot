import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Admin, AdminSession, IpIntelSettings, RemoteAccess, SessionList } from "../api/types";
import { App } from "../app/App";
import { IpReputation } from "../components/IpReputation";
import { Access } from "../lib/access";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { IpIntelForm, RemoteForm, SecurityPage, checkTiles, connectorText } from "./Security";

const TOKEN = "eyJhIjoiYWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXoxMjM0NTY3ODkwIiwidCI6Inh5eiJ9";
const err = (status: number, code: string, message: string) => json(status, { error: { code, message }, request_id: `req-${status}` });
const ago = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString();

function remote(extra: Partial<RemoteAccess> = {}): RemoteAccess {
  return {
    enabled: false,
    enabled_from_environment: false,
    console_domain: null,
    chat_domain: "chat.example.com",
    token_set: false,
    access_team_domain: null,
    access_aud: null,
    access_from_environment: false,
    console_domain_from_environment: false,
    token_from_environment: false,
    connector: { state: "stopped", connections: 0, detail: null, updated_at: null },
    checks: [],
    checked_at: null,
    ...extra,
  };
}

const onRemote = remote({
  enabled: true,
  console_domain: "console.example.com",
  token_set: true,
  access_team_domain: "team.cloudflareaccess.com",
  access_aud: "abcdef0123456789abcdef0123456789",
  connector: { state: "connected", connections: 4, detail: null, updated_at: ago(30) },
  checks: [
    { id: "connector", state: "ok", title: "Tunnel connector", detail: "4 connections to Cloudflare." },
    { id: "domain", state: "warn", title: "Console domain", detail: "Answers, but slowly." },
    { id: "access", state: "fail", title: "Cloudflare Access", detail: "No Access application found." },
    { id: "cookies", state: "unknown", title: "Secure cookies", detail: "Not checked yet." },
  ],
  checked_at: ago(120),
});

function session(extra: Partial<AdminSession>): AdminSession {
  return {
    id: "s-other",
    current: false,
    device: "Safari on iPhone",
    ip: "203.0.113.9",
    user_agent: "Mozilla/5.0",
    route: "console",
    created_at: ago(86400),
    last_seen_at: ago(300),
    expires_at: new Date(Date.now() + 3600_000).toISOString(),
    ...extra,
  };
}

const sessions: SessionList = {
  items: [
    session({ id: "s-other" }),
    session({ id: "s-me", current: true, device: "Firefox on Linux", ip: "192.168.1.20", route: "local", last_seen_at: ago(5) }),
  ],
  idle_timeout_s: 1800,
  absolute_timeout_s: 43200,
};

interface Backend {
  admin?: Admin;
  codesLeft?: number;
  remote?: RemoteAccess | Response;
  sessions?: SessionList | Response;
  more?: Route;
}

/** A signed-in backend for the security page; `more` answers anything else first. */
function backend({ admin = sampleUser("owner", { id: "me", email: "me@example.com" }), codesLeft = 5, remote: ra = onRemote, sessions: list = sessions, more }: Backend = {}): Route {
  return (m, p, body) => {
    const extra = more?.(m, p, body);
    if (extra) return extra;
    if (p === "/auth/me") return json(200, { admin, csrf_token: "c", recovery_codes_left: codesLeft });
    if (p === "/system/remote-access" && m === "GET") return ra instanceof Response ? ra : json(200, ra);
    if (p === "/auth/sessions" && m === "GET") return list instanceof Response ? list : json(200, list);
    return undefined;
  };
}

const section = async (name: string) => (await screen.findByRole("heading", { name })).closest("section") as HTMLElement;

describe("Remote access form logic", () => {
  it("keeps a stored token unless it is replaced, and checks the token's shape when asked for one", () => {
    const d = RemoteForm.fromRemote(onRemote);
    expect(RemoteForm.validate(d, onRemote)).toEqual({});
    expect(RemoteForm.toUpdate(d, onRemote).tunnel_token).toBeNull();
    const replacing = { ...d, replacing: true, token: "short" };
    expect(RemoteForm.validate(replacing, onRemote).token).toMatch(/does not look like a tunnel token/);
    expect(RemoteForm.toUpdate({ ...replacing, token: ` ${TOKEN} ` }, onRemote).tunnel_token).toBe(TOKEN);
  });

  it("refuses the chat domain, URLs and half-filled Access values", () => {
    const ra = remote();
    const d = { domain: "https://console.example.com/", token: TOKEN, replacing: false, team: "team.cloudflareaccess.com", aud: "" };
    expect(RemoteForm.validate(d, ra)).toMatchObject({ domain: expect.stringMatching(/without https/), aud: expect.stringMatching(/both Access fields/) });
    expect(RemoteForm.validate({ ...d, domain: "Chat.Example.com", aud: "abcdef0123456789" }, ra)).toEqual({ domain: expect.stringMatching(/different domain from the chat/) });
  });

  it("sends the environment's console domain and no token when both are set there", () => {
    const ra = { ...onRemote, console_domain_from_environment: true, token_from_environment: true };
    const d = { ...RemoteForm.fromRemote(ra), domain: "typed.example.com", replacing: true, token: "" };
    expect(RemoteForm.wantsToken(d, ra)).toBe(false);
    expect(RemoteForm.validate({ ...d, domain: "chat.example.com" }, ra)).toEqual({});
    expect(RemoteForm.toUpdate(d, ra)).toMatchObject({ console_domain: "console.example.com", tunnel_token: null });
  });

  it("turning off keeps every stored value", () => {
    expect(RemoteForm.toDisable(onRemote)).toEqual({ enabled: false, console_domain: "console.example.com", tunnel_token: null, access_team_domain: "team.cloudflareaccess.com", access_aud: onRemote.access_aud });
  });

  it("always lists the four checks in order, unknown when the server sent none", () => {
    expect(checkTiles([]).map((c) => [c.id, c.state])).toEqual([["connector", "unknown"], ["domain", "unknown"], ["access", "unknown"], ["cookies", "unknown"]]);
    const shuffled = [...onRemote.checks].reverse();
    expect(checkTiles(shuffled).map((c) => c.state)).toEqual(["ok", "warn", "fail", "unknown"]);
  });

  it("describes the connector", () => {
    expect(connectorText(onRemote.connector)).toBe("Connected to Cloudflare (4 connections).");
    expect(connectorText({ state: "not_deployed", connections: 0, detail: null, updated_at: null })).toMatch(/docker compose logs console-tunnel/);
  });
});

describe("Access and security: remote access", () => {
  it("shows the four check tiles, the connector and the chat's own tunnel", async () => {
    renderWithApi(<SecurityPage />, backend());
    const tiles = await screen.findByRole("list", { name: "Remote access checks" });
    const items = within(tiles).getAllByRole("listitem");
    expect(items.map((li) => li.getAttribute("data-state"))).toEqual(["ok", "warn", "fail", "unknown"]);
    expect(within(tiles).getByText("Needs a look")).toBeInTheDocument();
    expect(within(tiles).getByText("Not working")).toBeInTheDocument();
    expect(screen.getByText("Connected to Cloudflare (4 connections).")).toBeInTheDocument();
    expect(screen.getByText(/The chat keeps its own tunnel and domain, and the console still works on its published port/)).toBeInTheDocument();
    expect(screen.getByText(/2 minutes ago/)).toBeInTheDocument();
  });

  it("keeps a saved token behind Replace and saves without resending it", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, backend({ more: (m, p, body) => (p === "/system/remote-access" && m === "PUT" ? json(200, { ...onRemote, console_domain: (body as { console_domain: string }).console_domain }) : undefined) }));
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(document.querySelector("input[type=password]")).toBeNull();
    const domain = screen.getByLabelText("Console domain");
    await user.clear(domain);
    await user.type(domain, "Admin.Example.com");
    await user.click(screen.getByRole("button", { name: "Save remote access" }));
    expect(await screen.findByText(/Remote access saved/)).toBeInTheDocument();
    const put = calls.find((c) => c.method === "PUT");
    expect(put?.body).toEqual({ enabled: true, console_domain: "admin.example.com", tunnel_token: null, access_team_domain: "team.cloudflareaccess.com", access_aud: onRemote.access_aud });
  });

  it("asks for a new token after Replace, as a password field, and sends it", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, backend({ more: (m, p) => (p === "/system/remote-access" && m === "PUT" ? json(200, onRemote) : undefined) }));
    await user.click(await screen.findByRole("button", { name: "Replace" }));
    const token = screen.getByLabelText("Tunnel token");
    expect(token).toHaveAttribute("type", "password");
    await user.click(screen.getByRole("button", { name: "Save remote access" }));
    expect(await screen.findByText("Paste the tunnel token from Cloudflare.")).toBeInTheDocument();
    expect(screen.getByText("Fix the highlighted fields.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    await user.type(token, TOKEN);
    await user.click(screen.getByRole("button", { name: "Save remote access" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({ tunnel_token: TOKEN }));
  });

  it("asks for a token and says saving turns it on when nothing is set up", async () => {
    renderWithApi(<SecurityPage />, backend({ remote: remote() }));
    expect(await screen.findByLabelText("Tunnel token")).toHaveAttribute("type", "password");
    expect(screen.getByText("Saving turns remote access on.")).toBeInTheDocument();
    expect(screen.getByText("The console is only reachable on your network.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Turn off remote access" })).toBeNull();
    expect(screen.getAllByText("Not checked")).toHaveLength(4);
  });

  it("shows Access values from the environment as read-only with a note", async () => {
    renderWithApi(<SecurityPage />, backend({ remote: { ...onRemote, access_from_environment: true } }));
    expect(await screen.findByLabelText("Access team domain")).toHaveAttribute("readonly");
    expect(screen.getByLabelText("Access audience tag")).toHaveAttribute("readonly");
    expect(screen.getByText(/come from the server's environment/)).toBeInTheDocument();
  });

  it("locks the console domain and tunnel token set in the environment, and saves without them", async () => {
    const user = userEvent.setup();
    const ra = { ...onRemote, enabled: false, console_domain_from_environment: true, token_from_environment: true };
    const { calls } = renderWithApi(<SecurityPage />, backend({ remote: ra, more: (m, p) => (p === "/system/remote-access" && m === "PUT" ? json(200, { ...ra, enabled: true }) : undefined) }));
    expect(await screen.findByLabelText("Console domain")).toHaveAttribute("readonly");
    expect(screen.getByText(/Set by CONSOLE_DOMAIN in the server environment/)).toBeInTheDocument();
    expect(screen.getByText(/Set by CONSOLE_TUNNEL_TOKEN in the server environment/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Replace" })).toBeNull();
    expect(document.querySelector("input[type=password]")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Save remote access" }));
    expect(await screen.findByText(/Remote access saved/)).toBeInTheDocument();
    expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({ enabled: true, console_domain: "console.example.com", tunnel_token: null });
  });

  describe("says where the on or off comes from", () => {
    const fromEnv = { ...onRemote, console_domain_from_environment: true, token_from_environment: true };
    const onByEnv = /On because CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN are set/;
    const offHere = /Turned off here, so it stays off/;

    it("on because of the environment: says why and that turning it off is remembered", async () => {
      renderWithApi(<SecurityPage />, backend({ remote: { ...fromEnv, enabled_from_environment: true } }));
      expect(await screen.findByText(onByEnv)).toHaveTextContent(/stays off, also after a restart/);
      expect(screen.queryByText(offHere)).toBeNull();
      expect(screen.getByRole("button", { name: "Turn off remote access" })).toBeInTheDocument();
    });

    it("turned off here with the environment set: says it stays off and how to undo it", async () => {
      renderWithApi(<SecurityPage />, backend({ remote: { ...fromEnv, enabled: false } }));
      expect(await screen.findByText(offHere)).toHaveTextContent(/Save remote access to turn it back on/);
      expect(screen.queryByText(onByEnv)).toBeNull();
      expect(screen.getByText("Saving turns remote access on.")).toBeInTheDocument();
    });

    it("turned on here: no note about the environment", async () => {
      renderWithApi(<SecurityPage />, backend({ remote: fromEnv }));
      expect(await screen.findByRole("button", { name: "Turn off remote access" })).toBeInTheDocument();
      expect(screen.queryByText(onByEnv)).toBeNull();
      expect(screen.queryByText(offHere)).toBeNull();
    });

    it.each([
      ["only the domain", { console_domain_from_environment: true }],
      ["only the token", { token_from_environment: true }],
      ["neither", {}],
    ])("off with %s in the environment: no note about the environment", async (_name, env) => {
      renderWithApi(<SecurityPage />, backend({ remote: remote({ ...env, console_domain: "console.example.com" }) }));
      expect(await screen.findByText("Saving turns remote access on.")).toBeInTheDocument();
      expect(screen.queryByText(onByEnv)).toBeNull();
      expect(screen.queryByText(offHere)).toBeNull();
    });

    it("an older API without the flag shows no note", async () => {
      const older: Partial<RemoteAccess> = { ...fromEnv };
      delete older.enabled_from_environment;
      renderWithApi(<SecurityPage />, backend({ remote: older as RemoteAccess }));
      expect(await screen.findByRole("button", { name: "Turn off remote access" })).toBeInTheDocument();
      expect(screen.queryByText(onByEnv)).toBeNull();
    });

    it("turning off from the environment's default warns it sticks, sends enabled false, and then says it stays off", async () => {
      const user = userEvent.setup();
      const ra = { ...fromEnv, enabled_from_environment: true };
      const { calls } = renderWithApi(<SecurityPage />, backend({ remote: ra, more: (m, p) => (p === "/system/remote-access" && m === "PUT" ? json(200, { ...ra, enabled: false, enabled_from_environment: false }) : undefined) }));
      await user.click(await screen.findByRole("button", { name: "Turn off remote access" }));
      const dialog = screen.getByRole("dialog", { name: "Turn off remote access?" });
      expect(within(dialog).getByText(/stays off after a restart, even though CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN are set/)).toBeInTheDocument();
      await user.click(within(dialog).getByRole("button", { name: "Turn off remote access" }));
      expect(await screen.findByText(offHere)).toBeInTheDocument();
      expect(screen.queryByText(onByEnv)).toBeNull();
      expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({ enabled: false, console_domain: "console.example.com", tunnel_token: null });
    });

    it("the off dialog says nothing about the environment when it is not set there", async () => {
      const user = userEvent.setup();
      renderWithApi(<SecurityPage />, backend());
      await user.click(await screen.findByRole("button", { name: "Turn off remote access" }));
      const dialog = screen.getByRole("dialog", { name: "Turn off remote access?" });
      expect(within(dialog).queryByText(/CONSOLE_DOMAIN/)).toBeNull();
    });
  });

  it("runs Test connection and shows the fresh checks", async () => {
    const user = userEvent.setup();
    const fresh = { ...onRemote, checks: onRemote.checks.map((c) => ({ ...c, state: "ok" as const })) };
    const { calls } = renderWithApi(<SecurityPage />, backend({ more: (_m, p) => (p === "/system/remote-access/check" ? json(200, fresh) : undefined) }));
    await user.click(await screen.findByRole("button", { name: "Test connection" }));
    await waitFor(() => expect(screen.getAllByText("Working")).toHaveLength(4));
    expect(calls.find((c) => c.path === "/system/remote-access/check")?.method).toBe("POST");
  });

  it("confirms before turning remote access off", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, backend({ more: (m, p) => (p === "/system/remote-access" && m === "PUT" ? json(200, { ...onRemote, enabled: false, connector: { ...onRemote.connector, state: "stopped" } }) : undefined) }));
    await user.click(await screen.findByRole("button", { name: "Turn off remote access" }));
    const dialog = screen.getByRole("dialog", { name: "Turn off remote access?" });
    expect(within(dialog).getByText(/keeps working on its published port/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Turn off remote access" }));
    expect(await screen.findByText(/Remote access is off/)).toBeInTheDocument();
    expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({ enabled: false, tunnel_token: null, console_domain: "console.example.com" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows settings viewers the state read-only, with Test connection still on offer", async () => {
    const admin = sampleUser("custom", { permissions: { ...Access.none.permissions, settings: "edit" } });
    renderWithApi(<SecurityPage />, backend({ admin }));
    expect(await screen.findByText(/Only an owner can change remote access/)).toBeInTheDocument();
    expect(screen.getByLabelText("Console domain")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save remote access" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Turn off remote access" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Replace" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Test connection" })).toBeEnabled();
  });

  it("hides the section from users who cannot view settings", async () => {
    const admin = sampleUser("viewer");
    const { calls } = renderWithApi(<SecurityPage />, backend({ admin }));
    expect(await screen.findByRole("heading", { name: "Signed-in devices" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Two-factor sign-in" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Reach the console through Cloudflare" })).toBeNull();
    expect(calls.some((c) => c.path === "/system/remote-access")).toBe(false);
  });

  it("explains an older API and offers a retry", async () => {
    const user = userEvent.setup();
    let answer: Response = err(404, "not_found", "Not found");
    const { calls } = renderWithApi(<SecurityPage />, backend({ more: (m, p) => (p === "/system/remote-access" && m === "GET" ? answer : undefined) }));
    expect(await screen.findByText(/cannot show remote access settings yet/)).toBeInTheDocument();
    answer = json(200, onRemote);
    const box = await section("Reach the console through Cloudflare");
    await user.click(within(box).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("list", { name: "Remote access checks" })).toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/system/remote-access").length).toBe(2);
  });
});

describe("Access and security: signed-in devices", () => {
  it("lists devices with this one first and the timeouts in words", async () => {
    renderWithApi(<SecurityPage />, backend());
    const box = await section("Signed-in devices");
    const rows = await within(box).findAllByRole("row");
    expect(rows).toHaveLength(3); // header + 2
    expect(within(rows[1]!).getByText("Firefox on Linux")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("This device")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("Local network")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("192.168.1.20")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("just now")).toBeInTheDocument();
    expect(within(rows[2]!).getByText("Console domain")).toBeInTheDocument();
    expect(within(rows[2]!).getByText("5 minutes ago")).toBeInTheDocument();
    expect(within(rows[2]!).queryByText("This device")).toBeNull();
    expect(within(box).getByText(/signed out after 30 minutes without activity, and 12 hours after signing in/)).toBeInTheDocument();
  });

  it("signs out another device straight away and reads the list again", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, backend({ more: (m, p) => (m === "DELETE" && p === "/auth/sessions/s-other" ? new Response(null, { status: 204 }) : undefined) }));
    await user.click(await screen.findByRole("button", { name: "Sign out Safari on iPhone" }));
    expect(await screen.findByText("Signed out Safari on iPhone.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.filter((c) => c.path === "/auth/sessions" && c.method === "GET").length).toBeGreaterThanOrEqual(2);
  });

  it("signs out everywhere else and says how many", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, backend({ more: (_m, p) => (p === "/auth/sessions/revoke-others" ? json(200, { revoked: 1 }) : undefined) }));
    await user.click(await screen.findByRole("button", { name: "Sign out everywhere else" }));
    expect(await screen.findByText("Signed out 1 other device.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/auth/sessions/revoke-others")?.method).toBe("POST");
  });

  it("disables Sign out everywhere else when this is the only device", async () => {
    renderWithApi(<SecurityPage />, backend({ sessions: { ...sessions, items: [sessions.items[1]!] } }));
    expect(await screen.findByRole("button", { name: "Sign out everywhere else" })).toBeDisabled();
  });

  it("asks before signing out this device, then goes back to the sign-in page", async () => {
    const user = userEvent.setup();
    let signedIn = true;
    const route = backend({
      more: (m, p) => {
        if (m === "DELETE" && p === "/auth/sessions/s-me") {
          signedIn = false;
          return new Response(null, { status: 204 });
        }
        if (p === "/auth/me" && !signedIn) return err(401, "unauthenticated", "Sign in");
        if (p === "/overview") return json(200, { range: "24h", series: [], totals: {}, spend: { today_usd: "0", per_bot: [] }, pending: {} });
        return undefined;
      },
    });
    const { calls } = renderWithApi(<App />, route, "/security");
    await user.click(await screen.findByRole("button", { name: "Sign out Firefox on Linux (this device)" }));
    const dialog = screen.getByRole("dialog", { name: "Sign out of this device?" });
    await user.click(within(dialog).getByRole("button", { name: "Stay signed in" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);

    await user.click(screen.getByRole("button", { name: "Sign out Firefox on Linux (this device)" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Sign out" }));
    expect(await screen.findByLabelText("Email")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "DELETE")?.path).toBe("/auth/sessions/s-me");
  });

  it("shows the server's error and a retry when the list cannot be read", async () => {
    renderWithApi(<SecurityPage />, backend({ sessions: err(500, "internal", "Something went wrong on the server.") }));
    const box = await section("Signed-in devices");
    expect(await within(box).findByText(/Something went wrong on the server/)).toBeInTheDocument();
    expect(within(box).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("says what to do when the list is empty", async () => {
    renderWithApi(<SecurityPage />, backend({ sessions: { ...sessions, items: [] } }));
    expect(await screen.findByText(/No signed-in devices were listed/)).toBeInTheDocument();
  });
});

describe("Access and security: two-factor sign-in", () => {
  const created: Blob[] = [];
  beforeEach(() => {
    created.length = 0;
    Object.assign(URL, {
      createObjectURL: vi.fn((b: Blob) => {
        created.push(b);
        return "blob:codes";
      }),
      revokeObjectURL: vi.fn(),
    });
  });
  afterEach(() => vi.restoreAllMocks());

  const codes = ["k7m2-9xqp", "a1b2-c3d4", "e5f6-g7h8", "i9j0-k1l2", "m3n4-o5p6", "q7r8-s9t0", "u1v2-w3x4", "y5z6-a7b8", "c9d0-e1f2", "g3h4-i5j6"];

  it("points users without two-factor to their account page", async () => {
    renderWithApi(<SecurityPage />, backend({ admin: sampleUser("owner", { totp_enrolled: false }), codesLeft: 0 }));
    const box = await section("Two-factor sign-in");
    expect(await within(box).findByText("Off")).toBeInTheDocument();
    expect(within(box).getByRole("link", { name: "Set it up under Your account" })).toHaveAttribute("href", "/account");
    expect(within(box).queryByRole("button", { name: "Make new recovery codes" })).toBeNull();
  });

  it("shows how many recovery codes are left", async () => {
    renderWithApi(<SecurityPage />, backend({ codesLeft: 7 }));
    const box = await section("Two-factor sign-in");
    expect(await within(box).findByText("7")).toBeInTheDocument();
    expect(within(box).getByText("On")).toBeInTheDocument();
  });

  it("asks for a current code, then shows the new codes once with copy and download", async () => {
    const user = userEvent.setup();
    let left = 3;
    const route = backend({
      more: (_m, p, body) => {
        if (p === "/auth/totp/recovery-codes") {
          if ((body as { code: string }).code !== "123456") return err(401, "invalid_code", "That code is not right. Try the current one.");
          left = 10;
          return json(200, { codes });
        }
        if (p === "/auth/me") return json(200, { admin: sampleUser("owner", { id: "me", email: "me@example.com" }), csrf_token: "c", recovery_codes_left: left });
        return undefined;
      },
    });
    const { calls } = renderWithApi(<SecurityPage />, route);
    const box = await section("Two-factor sign-in");
    await user.click(await within(box).findByRole("button", { name: "Make new recovery codes" }));
    expect(within(box).getByText(/old recovery codes stop working/)).toBeInTheDocument();
    const input = within(box).getByLabelText("6-digit code");
    await user.type(input, "65x4321");
    expect(input).toHaveValue("654321");
    await user.click(within(box).getByRole("button", { name: "Make codes" }));
    expect(await within(box).findByText("That code is not right. Try the current one.")).toBeInTheDocument();
    expect(within(box).queryByRole("list", { name: "Your new recovery codes" })).toBeNull();

    await user.type(within(box).getByLabelText("6-digit code"), "123456");
    await user.click(within(box).getByRole("button", { name: "Make codes" }));
    const list = await within(box).findByRole("list", { name: "Your new recovery codes" });
    expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual(codes);
    expect(within(box).getByText(/shown only once/)).toBeInTheDocument();
    expect(within(box).getByText(/old recovery codes no longer work/)).toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/auth/totp/recovery-codes").map((c) => c.body)).toEqual([{ code: "654321" }, { code: "123456" }]);
    await waitFor(() => expect(within(box).getByText("10")).toBeInTheDocument());

    expect(within(box).getByRole("button", { name: "Copy codes" })).toBeInTheDocument();
    await user.click(within(box).getByRole("button", { name: "Download .txt" }));
    expect(created).toHaveLength(1);
    const text = await created[0]!.text();
    for (const c of codes) expect(text).toContain(c);
    expect(text).toContain("me@example.com");

    await user.click(within(box).getByRole("button", { name: "I have saved them" }));
    expect(within(box).queryByRole("list", { name: "Your new recovery codes" })).toBeNull();
  });

  it("does not mention old codes when making the first set", async () => {
    const user = userEvent.setup();
    renderWithApi(<SecurityPage />, backend({ codesLeft: 0, more: (_m, p) => (p === "/auth/totp/recovery-codes" ? json(200, { codes }) : undefined) }));
    const box = await section("Two-factor sign-in");
    await user.click(await within(box).findByRole("button", { name: "Make new recovery codes" }));
    expect(within(box).queryByText(/old recovery codes/)).toBeNull();
    await user.type(within(box).getByLabelText("6-digit code"), "123456");
    await user.click(within(box).getByRole("button", { name: "Make codes" }));
    await within(box).findByRole("list", { name: "Your new recovery codes" });
    expect(within(box).getByText(/shown only once/)).toBeInTheDocument();
    expect(within(box).queryByText(/old recovery codes/)).toBeNull();
  });

  it("goes back to sign-in when the session ended while making codes", async () => {
    const user = userEvent.setup();
    let signedIn = true;
    const route = backend({
      more: (_m, p) => {
        if (p === "/auth/totp/recovery-codes") {
          signedIn = false;
          return err(401, "unauthenticated", "Sign in");
        }
        if (p === "/auth/me" && !signedIn) return err(401, "unauthenticated", "Sign in");
        return undefined;
      },
    });
    renderWithApi(<App />, route, "/security");
    const box = await section("Two-factor sign-in");
    await user.click(await within(box).findByRole("button", { name: "Make new recovery codes" }));
    await user.type(within(box).getByLabelText("6-digit code"), "123456");
    await user.click(within(box).getByRole("button", { name: "Make codes" }));
    expect(await screen.findByLabelText("Email")).toBeInTheDocument();
  });

  it("warns when no recovery codes are left", async () => {
    renderWithApi(<SecurityPage />, backend({ codesLeft: 0 }));
    expect(await screen.findByText("You have no recovery codes.")).toBeInTheDocument();
  });
});

describe("Access and security: AbuseIPDB", () => {
  const KEY = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
  const off: IpIntelSettings = { configured: false, source: null, key_hint: null, max_age_days: 90 };
  const saved: IpIntelSettings = { configured: true, source: "dashboard", key_hint: "cdef", max_age_days: 90 };
  const fromEnv: IpIntelSettings = { configured: true, source: "env", key_hint: "9f9f", max_age_days: 30 };

  /** The security page with AbuseIPDB settings `start`; each PUT answers with `answer(body)`. */
  function intel(start: IpIntelSettings | Response, answer: (body: unknown) => Response = (b) => json(200, { ...saved, ...(b as object) }), admin?: Admin): Route {
    return backend({
      admin,
      more: (m, p, body) => {
        if (p !== "/ip-intel/settings") return undefined;
        if (m === "PUT") return answer(body);
        return start instanceof Response ? start : json(200, start);
      },
    });
  }
  const puts = (calls: { method: string; path: string; body: unknown }[]) => calls.filter((c) => c.method === "PUT" && c.path === "/ip-intel/settings").map((c) => c.body);

  describe("form logic", () => {
    it("asks for a key only when none is saved here or it is being replaced, never when the environment sets it", () => {
      expect(IpIntelForm.wantsKey(IpIntelForm.fromSettings(off), off)).toBe(true);
      expect(IpIntelForm.wantsKey(IpIntelForm.fromSettings(saved), saved)).toBe(false);
      expect(IpIntelForm.wantsKey({ ...IpIntelForm.fromSettings(saved), replacing: true }, saved)).toBe(true);
      expect(IpIntelForm.wantsKey({ ...IpIntelForm.fromSettings(fromEnv), replacing: true }, fromEnv)).toBe(false);
    });

    it.each(["0", "366", "-1", "1.5", "abc", "", " ", "1e2", "9999", "0x10"])("refuses a report age of %j", (maxAge) => {
      expect(IpIntelForm.validate({ key: "", replacing: false, maxAge }, off).maxAge).toBe("Enter whole days from 1 to 365.");
    });

    it.each([["1", 1], ["365", 365], [" 42 ", 42], ["090", 90]])("accepts a report age of %j", (maxAge, days) => {
      const d = { key: "", replacing: false, maxAge };
      expect(IpIntelForm.validate(d, off)).toEqual({});
      expect(IpIntelForm.toUpdate(d, off)).toEqual({ max_age_days: days });
    });

    it("sends a typed key trimmed, and leaves the key out otherwise so the saved one is kept", () => {
      expect(IpIntelForm.toUpdate({ key: ` ${KEY} `, replacing: false, maxAge: "90" }, off)).toEqual({ max_age_days: 90, api_key: KEY });
      expect(IpIntelForm.toUpdate({ key: KEY, replacing: false, maxAge: "90" }, saved)).toEqual({ max_age_days: 90 });
      expect(IpIntelForm.toUpdate({ key: KEY, replacing: true, maxAge: "90" }, fromEnv)).toEqual({ max_age_days: 90 });
    });

    it("refuses keys that cannot be real and an empty replacement", () => {
      for (const key of ["short", "has spaces in the middle of it ok", "<script>alert(1)</script>xxxxxxxxxx", "k".repeat(201)]) {
        expect(IpIntelForm.validate({ key, replacing: false, maxAge: "90" }, off).key).toMatch(/does not look like an AbuseIPDB key/);
      }
      // The server takes at most 200 characters, so the longest key the form allows is exactly that.
      expect(IpIntelForm.validate({ key: "k".repeat(200), replacing: false, maxAge: "90" }, off)).toEqual({});
      expect(IpIntelForm.validate({ key: "  ", replacing: true, maxAge: "90" }, saved).key).toMatch(/Paste the new key/);
      expect(IpIntelForm.validate({ key: "", replacing: false, maxAge: "90" }, off)).toEqual({});
    });
  });

  it("saves a first key without ever showing it again", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, intel(off));
    const box = await section("AbuseIPDB");
    expect(await within(box).findByText("No key is set, so addresses are not looked up.")).toBeInTheDocument();
    const help = within(box).getByRole("link", { name: "API page of your AbuseIPDB account" });
    expect(help).toHaveAttribute("href", "https://www.abuseipdb.com/account/api");
    expect(help).toHaveAttribute("target", "_blank");
    expect(help).toHaveAttribute("rel", "noopener noreferrer");
    const input = within(box).getByLabelText("API key");
    expect(input).toHaveAttribute("type", "password");
    await user.type(input, KEY);
    const age = within(box).getByLabelText("Report age (days)");
    await user.clear(age);
    await user.type(age, "30");
    await user.click(within(box).getByRole("button", { name: "Save AbuseIPDB settings" }));
    expect(await within(box).findByText("AbuseIPDB settings saved.")).toBeInTheDocument();
    expect(puts(calls)).toEqual([{ max_age_days: 30, api_key: KEY }]);
    expect(within(box).getByText(/Using the key saved here/)).toHaveTextContent("Using the key saved here (key ending cdef).");
    expect(box.querySelector("input[type=password]")).toBeNull();
    expect(document.body.textContent).not.toContain(KEY);
    expect(Array.from(document.querySelectorAll("input")).some((i) => i.value === KEY)).toBe(false);
  });

  it("saves just the report age and keeps the saved key", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, intel(saved));
    const box = await section("AbuseIPDB");
    const age = await within(box).findByLabelText("Report age (days)");
    await user.clear(age);
    await user.type(age, "365");
    await user.click(within(box).getByRole("button", { name: "Save AbuseIPDB settings" }));
    await within(box).findByText("AbuseIPDB settings saved.");
    expect(puts(calls)).toEqual([{ max_age_days: 365 }]);
  });

  it.each(["0", "366", "abc"])("does not send a report age of %s", async (value) => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, intel(saved));
    const box = await section("AbuseIPDB");
    const age = await within(box).findByLabelText("Report age (days)");
    await user.clear(age);
    await user.type(age, value);
    await user.click(within(box).getByRole("button", { name: "Save AbuseIPDB settings" }));
    expect(await within(box).findByText("Enter whole days from 1 to 365.")).toBeInTheDocument();
    expect(within(box).getByText("Fix the highlighted fields.")).toBeInTheDocument();
    expect(age).toHaveAttribute("aria-invalid", "true");
    expect(puts(calls)).toEqual([]);
  });

  it("clears the saved key after a second click", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, intel(saved, () => json(200, off)));
    const box = await section("AbuseIPDB");
    await user.click(await within(box).findByRole("button", { name: "Clear key" }));
    expect(puts(calls)).toEqual([]);
    await user.click(within(box).getByRole("button", { name: "Confirm clear" }));
    expect(await within(box).findByText(/The AbuseIPDB key is removed/)).toBeInTheDocument();
    expect(puts(calls)).toEqual([{ api_key: null }]);
    expect(within(box).getByText("No key is set, so addresses are not looked up.")).toBeInTheDocument();
    expect(within(box).getByLabelText("API key")).toHaveValue("");
  });

  it("replaces a saved key, and will not save an empty replacement", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, intel(saved));
    const box = await section("AbuseIPDB");
    await user.click(await within(box).findByRole("button", { name: "Replace key" }));
    await user.click(within(box).getByRole("button", { name: "Save AbuseIPDB settings" }));
    expect(await within(box).findByText("Paste the new key, or keep the saved one.")).toBeInTheDocument();
    expect(puts(calls)).toEqual([]);
    await user.click(within(box).getByRole("button", { name: "Keep saved key" }));
    expect(box.querySelector("input[type=password]")).toBeNull();
    await user.click(within(box).getByRole("button", { name: "Replace key" }));
    await user.type(within(box).getByLabelText("API key"), KEY);
    await user.click(within(box).getByRole("button", { name: "Save AbuseIPDB settings" }));
    await within(box).findByText("AbuseIPDB settings saved.");
    expect(puts(calls)).toEqual([{ max_age_days: 90, api_key: KEY }]);
  });

  it("explains that the server environment's key wins and offers no key to type or clear", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<SecurityPage />, intel(fromEnv, () => json(200, fromEnv)));
    const box = await section("AbuseIPDB");
    expect(await within(box).findByText(/Set by ABUSEIPDB_API_KEY in the server environment/)).toHaveTextContent("A key saved in the dashboard is not used while that is set.");
    expect(within(box).getByText(/Using the key from the server environment/)).toHaveTextContent("(key ending 9f9f)");
    expect(box.querySelector("input[type=password]")).toBeNull();
    expect(within(box).queryByRole("button", { name: "Clear key" })).toBeNull();
    expect(within(box).queryByRole("button", { name: "Replace key" })).toBeNull();
    await user.click(within(box).getByRole("button", { name: "Save AbuseIPDB settings" }));
    await within(box).findByText("AbuseIPDB settings saved.");
    expect(puts(calls)).toEqual([{ max_age_days: 30 }]);
  });

  it("shows the server's refusal and keeps the typed values", async () => {
    const user = userEvent.setup();
    const refuse = () => json(400, { error: { code: "validation_error", message: "Some fields are wrong.", fields: [{ path: "max_age_days", message: "too big" }] }, request_id: "req-v" });
    renderWithApi(<SecurityPage />, intel(off, refuse));
    const box = await section("AbuseIPDB");
    await user.type(await within(box).findByLabelText("API key"), KEY);
    await user.click(within(box).getByRole("button", { name: "Save AbuseIPDB settings" }));
    const alert = await within(box).findByRole("alert");
    expect(alert).toHaveTextContent("Some fields are wrong.");
    expect(alert).toHaveTextContent("too big");
    expect(within(box).getByLabelText("API key")).toHaveValue(KEY);
    expect(within(box).queryByText("AbuseIPDB settings saved.")).toBeNull();
  });

  it("shows settings viewers the state without letting them change it", async () => {
    const admin = sampleUser("custom", { permissions: { ...Access.none.permissions, settings: "view" } });
    const { calls } = renderWithApi(<SecurityPage />, intel(saved, undefined, admin));
    const box = await section("AbuseIPDB");
    expect(await within(box).findByText("View only.")).toBeInTheDocument();
    expect(within(box).getByLabelText("Report age (days)")).toBeDisabled();
    expect(within(box).getByRole("button", { name: "Replace key" })).toBeDisabled();
    expect(within(box).queryByRole("button", { name: "Clear key" })).toBeNull();
    expect(within(box).queryByRole("button", { name: "Save AbuseIPDB settings" })).toBeNull();
    expect(puts(calls)).toEqual([]);
  });

  it("is hidden from users who cannot view settings", async () => {
    const { calls } = renderWithApi(<SecurityPage />, intel(saved, undefined, sampleUser("viewer")));
    expect(await screen.findByRole("heading", { name: "Signed-in devices" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "AbuseIPDB" })).toBeNull();
    expect(calls.some((c) => c.path === "/ip-intel/settings")).toBe(false);
  });

  it("explains an older API that has no AbuseIPDB settings", async () => {
    renderWithApi(<SecurityPage />, intel(err(404, "not_found", "Not found")));
    const box = await section("AbuseIPDB");
    expect(await within(box).findByText(/cannot show AbuseIPDB settings yet/)).toBeInTheDocument();
    expect(within(box).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("lets an open reputation panel ask again once a key is saved", async () => {
    const user = userEvent.setup();
    let configured = false;
    const route = backend({
      more: (m, p, body) => {
        if (p === "/ip-intel/settings") {
          if (m === "PUT") configured = true;
          return json(200, m === "PUT" ? { ...saved, ...(body as object) } : off);
        }
        if (p === "/ip-intel/lookup")
          return configured
            ? json(200, { ip: "203.0.113.7", abuse_confidence_score: 100, total_reports: 1, distinct_reporters: 1, last_reported_at: null, country_code: null, usage_type: null, isp: null, domain: null, hostnames: [], is_tor: true, is_whitelisted: null, categories: [], checked_at: new Date().toISOString(), cached: false, report_url: "" })
            : err(409, "ip_intel_not_configured", "No key");
        return undefined;
      },
    });
    renderWithApi(
      <>
        <SecurityPage />
        <IpReputation ip="203.0.113.7" />
      </>,
      route,
    );
    expect(await screen.findByText(/no AbuseIPDB key is set/)).toBeInTheDocument();
    const box = await section("AbuseIPDB");
    await user.type(await within(box).findByLabelText("API key"), KEY);
    await user.click(within(box).getByRole("button", { name: "Save AbuseIPDB settings" }));
    expect(await screen.findByText("100% abuse confidence")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(/no AbuseIPDB key is set/)).toBeNull());
  });
});
