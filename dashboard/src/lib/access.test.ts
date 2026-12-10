import { describe, expect, it } from "vitest";
import { AREAS, type Admin, type Permissions } from "../api/types";
import { sampleUser } from "../test/fixtures";
import { Access, UserForm, UserRules } from "./access";

const none = Access.none.permissions;
const custom = (p: Partial<Permissions>, extra: Partial<Admin> = {}) => sampleUser("custom", { permissions: { ...none, ...p }, ...extra });

describe("Access.of", () => {
  it("matches the server presets", () => {
    expect(Access.presets.owner).toEqual(Object.fromEntries(AREAS.map((a) => [a, "edit"])));
    expect(Access.presets.editor).toMatchObject({ bots: "edit", requests: "view", providers: "view", settings: "none", users: "none" });
    expect(Access.presets.viewer).toMatchObject({ bots: "view", cost: "view", providers: "none", settings: "none", users: "none" });
  });

  it("is no access when signed out", () => {
    for (const raw of [null, undefined]) {
      const a = Access.of(raw);
      expect(AREAS.some((area) => a.can(area, "view"))).toBe(false);
    }
  });

  it("gives owners everything whatever map the server sent", () => {
    const a = Access.of({ role: "owner", permissions: { ...none } });
    expect(AREAS.every((area) => a.can(area, "edit"))).toBe(true);
    expect(a.isOwner).toBe(true);
  });

  it("orders levels none < view < edit", () => {
    const a = Access.of(custom({ bots: "view", knowledge: "edit" }));
    expect(a.can("bots")).toBe(true);
    expect(a.can("bots", "view")).toBe(true);
    expect(a.can("bots", "edit")).toBe(false);
    expect(a.can("knowledge", "view")).toBe(true);
    expect(a.can("knowledge", "none")).toBe(true);
    expect(a.can("requests", "view")).toBe(false);
  });

  it("treats missing areas, unknown areas and garbage levels as no access", () => {
    const raw = { bots: "EDIT", knowledge: "admin", requests: 2, bans: null, cost: ["edit"], extra_area: "edit", __proto__: { users: "edit" } };
    const a = Access.of({ role: "custom", permissions: raw as unknown as Permissions });
    expect(AREAS.some((area) => a.can(area, "view"))).toBe(false);
    expect(Object.keys(a.permissions).sort()).toEqual([...AREAS].sort());
  });

  it.each([undefined, null, "edit", 42, ["edit"], { bots: { level: "edit" } }])("survives a permissions value of %j", (raw) => {
    const a = Access.of({ role: "custom", permissions: raw as unknown as Permissions });
    expect(a.can("bots")).toBe(false);
  });

  it("reads an unknown or missing role as custom", () => {
    expect(Access.of({ role: "superadmin" as never, permissions: { ...none, bots: "edit" } }).role).toBe("custom");
    expect(Access.of({ permissions: { ...none } }).role).toBe("custom");
    expect(Access.of({ role: "superadmin" as never, permissions: { ...none, bots: "edit" } }).can("bots", "edit")).toBe(true);
  });

  it("compares two accesses", () => {
    expect(Access.of(sampleUser("editor")).equals(Access.of(sampleUser("editor")))).toBe(true);
    expect(Access.of(sampleUser("editor")).equals(Access.of(custom(Access.presets.editor)))).toBe(false);
    expect(Access.of(sampleUser("owner")).includes(Access.presets.editor)).toBe(true);
    expect(Access.of(sampleUser("viewer")).includes(Access.presets.editor)).toBe(false);
  });
});

describe("UserRules", () => {
  const owner = sampleUser("owner", { id: "o1" });
  const owner2 = sampleUser("owner", { id: "o2", email: "o2@example.com" });
  const editor = sampleUser("editor", { id: "e1" });
  const viewer = sampleUser("viewer", { id: "v1" });
  const manager = custom({ users: "edit", bots: "edit", knowledge: "view", requests: "view" }, { id: "m1" });

  it("lets nobody manage themselves", () => {
    const rules = new UserRules(owner, [owner, owner2]);
    expect(rules.lockReason(owner)).toMatch(/your account/i);
    expect(rules.lockReason(owner2)).toBeNull();
  });

  it("protects the last active owner from demotion, switching off and deletion", () => {
    const another = sampleUser("owner", { id: "o3" });
    const rules = new UserRules(another, [another, owner, sampleUser("owner", { id: "o4", is_active: false })]);
    expect(rules.isLastActiveOwner(owner)).toBe(false); // two active owners
    const solo = new UserRules(owner2, [owner, owner2]);
    expect(solo.isLastActiveOwner(owner)).toBe(false);
    const lone = new UserRules(owner, [owner, editor]);
    expect(lone.isLastActiveOwner(owner)).toBe(true);
    expect(lone.roleBlock("editor", owner)).toMatch(/at least one active owner/);
    expect(lone.roleBlock("owner", owner)).toBeNull();
    expect(lone.removalBlock(owner)).not.toBeNull();
    // An owner managing the only other active owner.
    const inactiveMe = new UserRules(owner2, [owner, { ...owner2, is_active: false }]);
    expect(inactiveMe.removalBlock(owner)).toMatch(/at least one active owner/);
  });

  it("keeps non-owners away from owners and from wider access", () => {
    const rules = new UserRules(manager, [owner, editor, viewer, manager]);
    expect(rules.canManage).toBe(true);
    expect(rules.lockReason(owner)).toMatch(/owner/);
    expect(rules.lockReason(editor)).toMatch(/more access than you/);
    expect(rules.lockReason(viewer)).toMatch(/more access than you/); // viewer reads bans, playground, cost
    expect(rules.lockReason(custom({ bots: "view" }, { id: "x" }))).toBeNull();
    expect(rules.roleBlock("owner")).toMatch(/Only an owner/);
    expect(rules.roleBlock("editor")).toMatch(/more access than you have/);
    expect(rules.roleBlock("custom")).toBeNull();
    expect(rules.mayGrant("bots", "edit")).toBe(true);
    expect(rules.mayGrant("knowledge", "edit")).toBe(false);
    expect(rules.mayGrant("settings", "view")).toBe(false);
    expect(rules.mayGrant("settings", "none")).toBe(true);
  });

  it("lets owners grant anything, and view-only users change nothing", () => {
    const rules = new UserRules(owner, [owner, editor]);
    expect(rules.roleBlock("owner")).toBeNull();
    expect(AREAS.every((a) => rules.mayGrant(a, "edit"))).toBe(true);
    const readOnly = new UserRules(custom({ users: "view" }, { id: "r" }), [owner, editor]);
    expect(readOnly.canManage).toBe(false);
    expect(readOnly.lockReason(editor)).toMatch(/not change/);
  });

  it("copes with being signed out and with an empty list", () => {
    const rules = new UserRules(null, []);
    expect(rules.canManage).toBe(false);
    expect(rules.isSelf(owner)).toBe(false);
    expect(rules.isLastActiveOwner(owner)).toBe(true);
  });
});

describe("UserForm", () => {
  it("starts new users as viewers", () => {
    const d = UserForm.blank();
    expect(d.role).toBe("viewer");
    expect(UserForm.toCreate({ ...d, email: "  New@Example.com ", password: "x".repeat(12) })).toEqual({ email: "New@Example.com", password: "x".repeat(12), role: "viewer" });
  });

  it("fills the table from a preset and turns into custom when a cell changes", () => {
    let d = UserForm.withRole(UserForm.blank(), "editor");
    expect(d.permissions).toEqual(Access.presets.editor);
    d = UserForm.withLevel(d, "settings", "view");
    expect(d.role).toBe("custom");
    expect(d.permissions).toEqual({ ...Access.presets.editor, settings: "view" });
    expect(UserForm.toCreate({ ...d, email: "a@b.co", password: "p".repeat(12) })).toEqual({ email: "a@b.co", password: "p".repeat(12), role: "custom", permissions: { ...Access.presets.editor, settings: "view" } });
    // Switching to custom keeps what is shown.
    expect(UserForm.withRole(UserForm.withRole(UserForm.blank(), "viewer"), "custom").permissions).toEqual(Access.presets.viewer);
  });

  it("sends only what changed", () => {
    const u = sampleUser("editor", { id: "e" });
    const d = UserForm.fromUser(u);
    expect(UserForm.toPatch(d, u)).toEqual({});
    expect(UserForm.toPatch({ ...d, isActive: false }, u)).toEqual({ is_active: false });
    expect(UserForm.toPatch({ ...d, password: "n".repeat(12) }, u)).toEqual({ password: "n".repeat(12) });
    expect(UserForm.toPatch(UserForm.withRole(d, "viewer"), u)).toEqual({ role: "viewer" });
    expect(UserForm.toPatch(UserForm.withLevel(d, "bots", "view"), u)).toEqual({ role: "custom", permissions: { ...Access.presets.editor, bots: "view" } });
    // Picking the same preset back is not a change.
    expect(UserForm.toPatch(UserForm.withRole(UserForm.withRole(d, "viewer"), "editor"), u)).toEqual({});
  });

  it("re-sends the role with a custom user's new map", () => {
    const u = custom({ bots: "view" }, { id: "c" });
    const d = UserForm.withLevel(UserForm.fromUser(u), "bots", "edit");
    expect(UserForm.toPatch(d, u)).toEqual({ role: "custom", permissions: { ...none, bots: "edit" } });
  });

  it("knows which changes sign the user out", () => {
    expect(UserForm.endsSessions({})).toBe(false);
    expect(UserForm.endsSessions({ is_active: true })).toBe(false);
    expect(UserForm.endsSessions({ is_active: false })).toBe(true);
    expect(UserForm.endsSessions({ password: "x" })).toBe(true);
    expect(UserForm.endsSessions({ role: "viewer" })).toBe(true);
  });

  it.each([
    ["", false],
    ["a@b", false],
    ["a@b.co", true],
    ["  a@b.co  ", true],
    ["two words@b.co", false],
    ["a@@b.co", false],
    ["<script>@x.io", true], // the server lowercases and stores it; the page shows it as text
    [`${"a".repeat(250)}@b.co`, false],
  ])("checks the email %j", (email, ok) => {
    expect(UserForm.emailProblem(email) === null).toBe(ok);
  });
});
