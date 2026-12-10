import { AREAS, LEVELS, ROLES, type Admin, type AdminCreate, type AdminUpdate, type Area, type Level, type Permissions, type Role } from "../api/types";

type Preset = Exclude<Role, "custom">;
const RANK: Record<Level, number> = { none: 0, view: 1, edit: 2 };
const all = (level: Level) => Object.fromEntries(AREAS.map((a) => [a, level])) as Permissions;

/**
 * What one user can see and change. Mirrors the server's AccessPolicy so the dashboard can
 * hide what would only fail. The server still decides; anything we do not recognise counts as no access.
 */
export class Access {
  static readonly presets: Record<Preset, Permissions> = {
    owner: all("edit"),
    editor: { bots: "edit", knowledge: "edit", requests: "view", bans: "edit", playground: "edit", cost: "view", providers: "view", settings: "none", users: "none" },
    viewer: { bots: "view", knowledge: "view", requests: "view", bans: "view", playground: "view", cost: "view", providers: "none", settings: "none", users: "none" },
  };

  static readonly roleInfo: Record<Role, { label: string; summary: string }> = {
    owner: { label: "Owner", summary: "Everything, including users and settings. Cannot be limited." },
    editor: { label: "Editor", summary: "Runs the bots day to day: bots, knowledge, bans and tests. Reads logs, spend and providers." },
    viewer: { label: "Viewer", summary: "Reads bots, knowledge, logs, bans, tests and spend. Changes nothing." },
    custom: { label: "Custom", summary: "Pick a level for each area yourself." },
  };

  static readonly areaInfo: Record<Area, { label: string; about: string }> = {
    bots: { label: "Bots", about: "Bot setup, look, embed code" },
    knowledge: { label: "Knowledge", about: "Sources, review queue, retrieval preview" },
    requests: { label: "Requests", about: "Message log, score history, Overview" },
    bans: { label: "Bans", about: "Bans, permanent review, exempt list" },
    playground: { label: "Playground", about: "Test sets; runs need edit (they spend money)" },
    cost: { label: "Cost analysis", about: "Spend reports and the calculator" },
    providers: { label: "Providers & pricing", about: "Model keys and prices; model pickers need view" },
    settings: { label: "Settings", about: "Gateway policy, defaults, signing keys" },
    users: { label: "Users", about: "Who can sign in and what they can do" },
  };

  static readonly levelInfo: Record<Level, string> = { none: "No access", view: "View", edit: "Edit" };

  static readonly none = new Access("custom", all("none"));

  constructor(
    readonly role: Role,
    readonly permissions: Permissions,
  ) {}

  /** Reads a user as the server sent it. Garbage roles become custom, garbage levels become none. */
  static of(admin: Partial<Pick<Admin, "role" | "permissions">> | null | undefined): Access {
    if (!admin) return Access.none;
    const role = Access.role(admin.role);
    return new Access(role, role === "owner" ? Access.presets.owner : Access.permissions(admin.permissions));
  }

  static role(raw: unknown): Role {
    return (ROLES as readonly unknown[]).includes(raw) ? (raw as Role) : "custom";
  }

  static level(raw: unknown): Level {
    return (LEVELS as readonly unknown[]).includes(raw) ? (raw as Level) : "none";
  }

  /** A full map from whatever came in: missing or unknown areas and levels are none. */
  static permissions(raw: unknown): Permissions {
    const source = raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
    return Object.fromEntries(AREAS.map((a) => [a, Access.level(Object.hasOwn(source, a) ? source[a] : undefined)])) as Permissions;
  }

  /** The map a role grants: the preset, or the given map for custom. */
  static effective(role: Role, custom: Permissions): Permissions {
    return role === "custom" ? Access.permissions(custom) : { ...Access.presets[role] };
  }

  static covers(have: Level, need: Level): boolean {
    return RANK[have] >= RANK[need];
  }

  get isOwner(): boolean {
    return this.role === "owner";
  }

  can(area: Area, level: Level = "view"): boolean {
    return Access.covers(this.permissions[area] ?? "none", level);
  }

  equals(other: Access): boolean {
    return this.role === other.role && AREAS.every((a) => this.permissions[a] === other.permissions[a]);
  }

  /** True when this access reaches at least `other` in every area. */
  includes(other: Permissions): boolean {
    return AREAS.every((a) => this.can(a, other[a]));
  }
}

/**
 * The server's rules for managing other users, so the page can disable a control and say why
 * instead of letting a save fail. Every reason here matches what the API would answer.
 */
export class UserRules {
  readonly mine: Access;

  constructor(
    private readonly me: Admin | null,
    private readonly users: Admin[],
  ) {
    this.mine = Access.of(me);
  }

  get canManage(): boolean {
    return this.mine.can("users", "edit");
  }

  isSelf(target: Admin): boolean {
    return !!this.me && target.id === this.me.id;
  }

  isLastActiveOwner(target: Admin): boolean {
    if (Access.role(target.role) !== "owner" || !target.is_active) return false;
    return this.users.filter((u) => Access.role(u.role) === "owner" && u.is_active).length <= 1;
  }

  /** Why nothing about this user can be changed by me, or null when I can manage them. */
  lockReason(target: Admin): string | null {
    if (!this.canManage) return "You can see users but not change them.";
    if (this.isSelf(target)) return "This is your account. Nobody can change their own role, access or status. Change your password under Your account.";
    if (!this.mine.isOwner && Access.role(target.role) === "owner") return "Only an owner can manage another owner.";
    if (!this.mine.includes(Access.of(target).permissions)) return "You cannot manage a user with more access than you.";
    return null;
  }

  /** Why this role cannot be given (optionally to a given user), or null. */
  roleBlock(role: Role, target?: Admin): string | null {
    if (target && role !== "owner" && this.isLastActiveOwner(target)) return "There must always be at least one active owner.";
    if (role === "owner" && !this.mine.isOwner) return "Only an owner can make someone an owner.";
    if (role !== "custom" && !this.mine.includes(Access.presets[role])) return "You cannot give more access than you have.";
    return null;
  }

  /** Whether I may hand out this level in this area. */
  mayGrant(area: Area, level: Level): boolean {
    return this.mine.can(area, level);
  }

  /** Why this user cannot be switched off or deleted, or null. */
  removalBlock(target: Admin): string | null {
    return this.lockReason(target) ?? (this.isLastActiveOwner(target) ? "There must always be at least one active owner." : null);
  }
}

export interface UserDraft {
  email: string;
  password: string;
  role: Role;
  permissions: Permissions;
  isActive: boolean;
  /** Must set up two-factor (and may not skip it or turn it off). */
  totpRequired: boolean;
}

/** Add/edit user form logic, kept out of the component (like BotForm and SettingsForm). */
export class UserForm {
  static blank(): UserDraft {
    return { email: "", password: "", role: "viewer", permissions: { ...Access.presets.viewer }, isActive: true, totpRequired: false };
  }

  static fromUser(u: Admin): UserDraft {
    const access = Access.of(u);
    return { email: u.email, password: "", role: access.role, permissions: { ...access.permissions }, isActive: u.is_active, totpRequired: u.totp_required };
  }

  /** Picking a preset fills the table with it; picking custom keeps what is shown. */
  static withRole(d: UserDraft, role: Role): UserDraft {
    return { ...d, role, permissions: Access.effective(role, d.permissions) };
  }

  /** Changing any cell turns the role into custom. */
  static withLevel(d: UserDraft, area: Area, level: Level): UserDraft {
    return { ...d, role: "custom", permissions: { ...d.permissions, [area]: level } };
  }

  static passwordProblem(pw: string): string | null {
    if (pw.length < 12) return "At least 12 characters.";
    if (pw.length > 256) return "At most 256 characters.";
    return null;
  }

  static emailProblem(email: string): string | null {
    const e = email.trim();
    if (e.length < 3 || e.length > 254) return "Between 3 and 254 characters.";
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(e) ? null : "Enter an email address such as name@example.com.";
  }

  static toCreate(d: UserDraft): AdminCreate {
    const body: AdminCreate = { email: d.email.trim(), password: d.password, role: d.role };
    if (d.role === "custom") body.permissions = { ...d.permissions };
    if (d.totpRequired) body.totp_required = true;
    return body;
  }

  /** Only what changed. `{}` means nothing to save. */
  static toPatch(d: UserDraft, original: Admin): AdminUpdate {
    const before = UserForm.fromUser(original);
    const patch: AdminUpdate = {};
    const accessChanged = d.role !== before.role || AREAS.some((a) => d.permissions[a] !== before.permissions[a]);
    if (accessChanged) {
      patch.role = d.role;
      if (d.role === "custom") patch.permissions = { ...d.permissions };
    }
    if (d.isActive !== before.isActive) patch.is_active = d.isActive;
    if (d.password) patch.password = d.password;
    if (d.totpRequired !== before.totpRequired) patch.totp_required = d.totpRequired;
    return patch;
  }

  /** The server signs the user out everywhere for these changes. Requiring two-factor
   * of someone who has not set it up counts too: they must sign in again and set it up. */
  static endsSessions(p: AdminUpdate, target?: Admin): boolean {
    const mustEnrol = p.totp_required === true && !!target && !target.totp_enrolled;
    return p.role !== undefined || p.permissions !== undefined || p.password !== undefined || p.is_active === false || mustEnrol;
  }
}
