# Admin login

The dashboard uses local admin accounts, a password, an optional TOTP second factor, cookie sessions and CSRF protection. Two-factor is optional unless it is required for that user (the **Require two-factor sign-in** switch on the Users page) or for everyone (**Require two-factor for every user** under Settings). Once someone has enrolled, the code is asked for at every sign-in and can never be skipped. Everything is relative to `/api/v1` and goes through the dashboard's nginx, so the browser sees one origin.

```mermaid
sequenceDiagram
    autonumber
    actor A as Admin
    participant SPA as Dashboard SPA
    participant N as nginx
    participant API as api-admin
    participant R as Redis
    participant DB as Postgres
    A->>SPA: Email and password
    SPA->>N: POST /api/v1/auth/login
    N->>API: proxy
    API->>R: Check login limits (5 per email+IP, 20 per IP, 15 min)
    API->>DB: Load admin, verify argon2 hash (same work if unknown)
    alt wrong password, unknown email, or disabled
        API-->>SPA: 401 invalid_credentials
    else ok
        API-->>SPA: Set __Host-scb_pending (5 min) and __Host-scb_csrf, status totp_required, totp_setup_required or totp_setup_offered
    end
    opt no TOTP yet (setup required or offered)
        SPA->>API: POST /auth/totp/setup (X-CSRF-Token)
        API-->>SPA: secret and otpauth URI (shown once)
        A->>A: Scan QR in authenticator app
    end
    opt totp_setup_offered and the admin picks Skip for now
        SPA->>API: POST /auth/totp/skip (pending cookie, X-CSRF-Token)
        API->>DB: Re-check: still no TOTP, not required for the user, not required for everyone
        alt now enrolled or required
            API-->>SPA: 403 totp_required (pending login kept, setup still possible)
        else may skip
            API->>R: Drop the pending login (a replay gets 401)
            API->>DB: Create admin_sessions row
            API-->>SPA: Set __Host-scb_session, return admin and csrf_token
        end
    end
    A->>SPA: 6 digit code
    SPA->>API: POST /auth/totp/verify (pending cookie, X-CSRF-Token)
    API->>R: Replay check for the code
    API->>DB: Create admin_sessions row (token hash)
    API-->>SPA: Set __Host-scb_session (12 h), rotate csrf cookie, return admin and csrf_token
    SPA->>API: Later calls with cookie + X-CSRF-Token on every write
```

## Cookies

| Cookie | Flags | Purpose |
|---|---|---|
| `__Host-scb_pending` (plain `scb_pending` on LAN http) | HttpOnly, SameSite=Strict, 5 min | Between the password step and TOTP |
| `__Host-scb_session` | HttpOnly, SameSite=Strict, 12 h absolute, ends after 30 min idle | The signed-in session |
| `__Host-scb_csrf` | SameSite=Strict, readable by JavaScript | CSRF token |

On a secure transport all three are `Secure` with `Path=/`, and the `__Host-` prefix means the browser only accepts them from a secure origin with no `Domain`. A request counts as secure when it is `https` (or the proxy sends `X-Forwarded-Proto: https`), when Cloudflare Access is configured, or when the host is `localhost`, `127.0.0.1` or `[::1]`.

!!! warning "Plain http on a LAN address"
    Browsers would not store `Secure` or `__Host-` cookies over plain `http://` on a LAN address, so the admin API drops the prefix and the flag there, logs a warning once, and the dashboard shows an insecure-connection banner. Open the dashboard through `http://127.0.0.1:8090` or put HTTPS in front of it. See [Troubleshooting](../operations/troubleshooting.md#dashboard-over-lan-http).

## CSRF: double submit

```mermaid
sequenceDiagram
    participant B as Browser
    participant API as api-admin
    B->>API: POST /api/v1/bots (cookie scb_csrf, header X-CSRF-Token)
    API->>API: header equals cookie? bound to this session?
    API->>API: Origin header, if present, matches host?
    alt both match
        API-->>B: 201
    else mismatch or missing
        API-->>B: 403 csrf_failed
    end
```

Every `POST`, `PUT`, `PATCH` and `DELETE` (except `POST /auth/login`) must send `X-CSRF-Token` equal to the CSRF cookie (`__Host-scb_csrf`, or `scb_csrf` on LAN http), and `fetch` must use `credentials: "same-origin"`.

## Guard rails

- Wrong password, unknown email and disabled account all return the same `401 invalid_credentials` after the same amount of work.
- Five wrong TOTP codes burn the pending login.
- A TOTP code is accepted once. A replay returns `401 invalid_code`.
- Changing a password ends the admin's other sessions.
- A session ends after 30 minutes without a request, and 12 hours after sign-in at the latest. Users can list their sessions and sign out other devices under **Access and security**.
- The two-factor step also takes a recovery code. Each one works once. See [Recovery codes](../dashboard/security.md#recovery-codes).
- Skipping two-factor only works from a pending login, and the server checks again at that moment whether it is allowed: an enrolled account, a user with **Require two-factor sign-in**, or the install-wide switch all answer `403 totp_required`. What the login step said is never trusted.
- Turning on the requirement for a user who has not enrolled signs them out; turning on **Require two-factor for every user** signs out everyone who has not enrolled (and is refused while the person flipping it has no two-factor themselves).

## Two-factor after sign-in

A signed-in user can set up two-factor later from **Your account**, or turn it off there when it is not required of them. These calls need the session and the CSRF token, and wrong codes count against the same per-admin lockout as the login code.

```mermaid
stateDiagram-v2
    [*] --> Off: created or reset (no TOTP)
    Off --> Off: sign in and skip (only when not required)
    Off --> Setting_up: POST /auth/totp/enrol
    Setting_up --> On: POST /auth/totp/enrol/confirm with a right code
    Setting_up --> Off: setup expires after 5 min
    On --> Off: POST /auth/totp/disable with a current code (refused when required)
    On --> Off: a manager uses Reset two-factor
    On --> On: every sign-in asks for the code
```

Enrolling or turning two-factor off signs out the user's other sessions. All of it is audited: `admin.auth.totp_skipped`, `totp_skip_refused`, `totp_enrolled`, `totp_disabled`, `totp_disable_refused`, plus `totp_failed` and `totp_locked`.
- With Cloudflare Access configured, the admin API also verifies `Cf-Access-Jwt-Assertion` before any of this. See [Remote console](../getting-started/remote-console.md).

## First admin

The first account comes from `ADMIN_BOOTSTRAP_EMAIL` and `ADMIN_BOOTSTRAP_PASSWORD` on first start. That account is offered TOTP at its first login and may skip it; set it up early, especially if the dashboard is reachable from outside your LAN. See [First admin](../getting-started/first-admin.md).
