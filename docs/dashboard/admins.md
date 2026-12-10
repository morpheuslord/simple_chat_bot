# Users and access

The **Users** page (`/users`; old `/admins` links redirect there) lists everyone who
can sign in to the dashboard. Everyone signs in with a password and a TOTP second
factor, and each user has a **role** that decides which parts of the dashboard they
can see or change. The API keeps the `/admins` path; see
[Admin API, section 9](../admin-api.md).

## Roles

| Role | What it gives |
|---|---|
| `owner` | Everything, always. An owner cannot be limited. Only an owner can make someone an owner or change an owner's account. |
| `editor` | Runs the bots day to day: changes bots, knowledge, bans and the playground; reads requests, cost and providers. No settings, no user management. |
| `viewer` | Reads bots, knowledge, requests, bans, the playground and cost. Changes nothing. No providers, settings or users. |
| `custom` | Exactly the levels you pick per area. Areas you leave out are `none`. |

Each **area** has one of three **levels**: `none` (hidden), `view` (can read) or
`edit` (can read and change).

| Area | Covers | owner | editor | viewer |
|---|---|---|---|---|
| `bots` | Bots, their look, embed snippet and media | edit | edit | view |
| `knowledge` | Sources, chunks, images, review queue, retrieval preview | edit | edit | view |
| `requests` | Request log, transcripts, IP score history, the Overview page | edit | view | view |
| `bans` | Bans, permanent-ban review, exemptions | edit | edit | view |
| `playground` | Playground runs, test sets, test cases and test runs | edit | edit | view |
| `cost` | Actual spend, token averages, the cost calculator | edit | view | view |
| `providers` | Model providers and model prices | edit | view | none |
| `settings` | Gateway policy and system settings, signing keys | edit | none | none |
| `users` | This page: dashboard users and their access | edit | none | none |

Some pages lean on more than one area:

- Running the playground or a test set needs `playground: edit`, because it calls
  real models and spends money. The retrieval preview and the cost calculator only
  need `view`.
- Picking a bot (Knowledge, Playground, the Overview and Cost filters) needs
  `bots: view`.
- Picking a model (bot editor, playground overrides, cost calculator) needs
  `providers: view`. Editors have it; viewers do not.
- The **Score history** tab on Bans reads the request log, so it needs
  `requests: view`.

The page shows the same comparison under **Compare the preset roles**.

## The page

At the top, **How access works** states the rules below, so nobody is surprised by a
refused save. Under it is the user table: email (yours is marked **you**), role,
whether the account can sign in, whether two-factor is set up, and when it was
created.

Each row has **Edit**, or **View** when you cannot change that user. **View** opens
the same drawer read-only, with the reason at the top.

You need `users: edit` to add, change or remove users. With `users: view` the page
is read-only: no **Add user** button, and every row opens with **View**.

### Add a user

**Add user** opens a drawer:

1. **Email**, and a **password** of 12 to 256 characters. Share the password safely;
   the new user sets up two-factor the first time they sign in.
2. **Role**: Owner, Editor, Viewer or Custom. New users start as **Viewer** (or as
   Custom with no access, if even Viewer is more than you have).
3. The **access table** shows the effective level of every area. Picking a preset
   fills the table. Changing any cell switches the role to **Custom** and keeps the
   other cells as they were.

### Edit a user

The same drawer, plus:

| Control | Effect |
|---|---|
| Role and access table | Changes the role or the per-area levels. Saving ends that user's sessions. |
| **Can sign in** | Switching it off signs them out at once. Their history stays. |
| **New password** | Optional; leave empty to keep the current one. Setting one ends their sessions. |
| **Reset two-factor** | Asks to confirm, then clears their TOTP secret and signs them out. They enrol a new device at their next sign-in. |
| **Delete user** | Opens a confirmation. Deleting cannot be undone; their past actions stay in the audit log. |

**Save changes** sends only what changed and stays disabled until something has
changed. When the change will sign the user out, the drawer's footer says so before
you save.

### Rules that always hold

The server enforces these. The page applies them too: it disables the control and
shows the reason instead of letting the save fail.

- **Nobody changes their own role or access, or deactivates or deletes themselves**
  (`409`). Your own row opens read-only; change your password under
  [Your account](#your-account).
- **There is always at least one active owner.** Demoting, deactivating or deleting
  the last one is refused (`409`), even when two owners try to demote each other at
  the same moment.
- **Only an owner can make someone an owner or manage an owner's account** (`403`).
  Other managers see the Owner role disabled and owner rows as **View**.
- **Nobody gives more than they have.** Someone who is not an owner can only manage
  users whose access is no wider than their own, and cannot hand out more than they
  have (`403`). Roles and table cells above your own access are disabled. This stops
  a user manager from taking over a stronger account by resetting its password.
- **Saving a change to someone's role, access, password or sign-in status ends all
  their sessions**, so the change applies at once. A user whose role changes simply
  signs in again.
- The first user created from the environment at install time is an owner. When
  upgrading, every existing user becomes an owner, so nobody loses access.

If the server still refuses something (for example another owner changed the same
user a moment earlier), its message is shown in the drawer with the request id.

```mermaid
flowchart TD
    A["Add user with a role"] --> B["First login"]
    B --> C["Password"]
    C --> D["Scan QR, confirm code"]
    D --> E["Active"]
    E --> F["Reset two-factor"]
    F --> B
    E --> H["Change role, access or password"]
    H --> B
    E --> G["Switch off sign-in"]
    G -.-> E
```

## Your account

Click your email at the bottom of the sidebar to open **Your account** (`/account`).
Every user can open it, whatever their role. It shows:

- your role and a read-only table of your access in every area;
- **Change your password**: current password, then the new one twice (12 to 256
  characters). Your other sessions are signed out.

## What each user sees

The dashboard follows the signed-in user's access:

- **Menu.** An area at `none` is not in the menu. Overview counts as part of
  `requests`. If you cannot open Overview, the dashboard opens the first page you
  can use. With no access at all, it shows "No access yet" with a link to Your
  account.
- **No-access pages.** Opening the address of a hidden page (an old bookmark, for
  example) shows a short "no access" note instead of a broken page.
- **View-only pages.** At `view`, a page shows a **View only** note and leaves out
  its change controls:

| Page | Left out at `view` |
|---|---|
| Bans | Ban form, Unban, Make permanent, Dismiss flag, adding or removing exemptions |
| Knowledge | Uploads, adding URLs, Re-ingest, Delete, approve or exclude, review bulk actions |
| Model playground | Run and Compare tabs; creating, editing or deleting test sets and cases; starting or cancelling runs. Test sets and past runs stay readable. |
| Providers and pricing | Adding, testing, enabling or deleting providers, replacing credentials, editing or importing prices |
| Settings | Save button; every field and the key rotation are disabled |
| Users | Add user; every row opens read-only |

Overview, Requests and Cost analysis have nothing to leave out: reading them is all
they do.

**When access changes mid-session.** If the server refuses a call with `403`, the
dashboard re-reads your access. If it changed, a notice at the top says so and the
menu and pages update. A change of role or access normally ends your sessions
anyway; the next call then gets `401` and you are back at the sign-in page.

## Good practice

- Use one account per person. Every action is audited with the user's id
  (`admin.admin.create`, `update`, `reset_totp` and `delete` for this page).
- Give people the smallest role that lets them do their job; `viewer` for anyone who
  only needs to look.
- Remove people when they leave rather than just switching off sign-in, if policy
  allows.
- Keep at least two owners so a lost authenticator is not a lockout.
