# First admin

## Create the account

The first admin comes from the environment on the **first start only**, and is an **owner** (full access, including user management):

- `ADMIN_BOOTSTRAP_EMAIL`
- `ADMIN_BOOTSTRAP_PASSWORD` (at least 12 characters, the app refuses to start with a shorter one)

The account is created on the `api-admin` start when no admin exists with that email. Changing these variables later does nothing. Both variables must be set together, or neither.


## Sign in

```mermaid
flowchart LR
    A["Open dashboard"] --> B["Email + password"]
    B --> C{"TOTP enrolled?"}
    C -->|no| D["Scan QR<br/>enter 6 digit code"]
    C -->|no, not required| S["Skip for now"]
    C -->|yes| E["Enter 6 digit code"]
    D --> F["Dashboard"]
    S --> F
    E --> F
```

1. Open `http://127.0.0.1:8090`.
2. Enter the bootstrap email and password.
3. On first login the dashboard shows a **QR code**. Scan it with an authenticator app (any TOTP app works). The secret is shown **once**.
4. Enter the 6 digit code.

Two-factor is optional, so step 3 also has **Skip for now**. Skipping is fine for a first look on a LAN, but set it up soon from **Your account** (the dashboard keeps reminding you), and turn on **Require two-factor for every user** under **Settings** before the dashboard is reachable from anywhere else. Without two-factor, a leaked password is all it takes to get in.

## Clean up

After you can sign in:

1. Remove `ADMIN_BOOTSTRAP_PASSWORD` from the environment.
2. Run `docker compose up -d` again so `api-admin` restarts without it.
3. Change your password under **Your account** (click your email at the bottom of the sidebar) if you want one that never lived in an environment file.

## Add more users

**Users** page, **Add user**: email, an initial password and a role (owner, editor, viewer, or custom with a level per area). A new user is offered TOTP at their first login and may skip it, unless you switch on **Require two-factor sign-in** for them (or for everyone under Settings). You cannot change your own role or access, or switch off or delete yourself, and there is always at least one active owner. See [Users and access](../dashboard/admins.md).

## Lost your authenticator

If you made recovery codes, choose **Use a recovery code instead** on the two-factor step and enter one. Each code works once. Then make a new set under **Access and security**. See [Recovery codes](../dashboard/security.md#recovery-codes).

Without a recovery code, an owner (or anyone with `users: edit` and at least your access) can use **Reset two-factor** on your account. If you are the only owner, clear the secret directly in the database, then sign in again and enrol a new device:

```bash
docker compose exec postgres psql -U scb -d scb -c "UPDATE admins SET totp_secret = NULL WHERE email = 'you@example.com';"
```
