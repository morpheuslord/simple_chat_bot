# First admin

## Create the account

The first admin comes from the environment on the **first start only**:

- `ADMIN_BOOTSTRAP_EMAIL`
- `ADMIN_BOOTSTRAP_PASSWORD` (at least 12 characters, the app refuses to start with a shorter one)

The account is created on the `api-admin` start when no admin exists with that email. Changing these variables later does nothing. Both variables must be set together, or neither.


## Sign in

```mermaid
flowchart LR
    A["Open dashboard"] --> B["Email + password"]
    B --> C{"TOTP enrolled?"}
    C -->|no| D["Scan QR<br/>enter 6 digit code"]
    C -->|yes| E["Enter 6 digit code"]
    D --> F["Dashboard"]
    E --> F
```

1. Open `http://127.0.0.1:8090`.
2. Enter the bootstrap email and password.
3. On first login the dashboard shows a **QR code**. Scan it with an authenticator app (any TOTP app works). The secret is shown **once**.
4. Enter the 6 digit code.

## Clean up

After you can sign in:

1. Remove `ADMIN_BOOTSTRAP_PASSWORD` from the environment.
2. Redeploy the stack.
3. Change your password from the dashboard if you want one that never lived in an environment file.

## Add more admins

**Admins** page, **Add admin**. A new admin enrols TOTP at their first login. You cannot deactivate yourself or the last active admin. See [Admins](../dashboard/admins.md).

## Lost your authenticator

Another admin can use **Reset TOTP** on your account. If you are the only admin, clear the secret directly in the database, then sign in again and enrol a new device:

```bash
docker compose exec postgres psql -U scb -d scb -c "UPDATE admins SET totp_secret = NULL WHERE email = 'you@example.com';"
```
