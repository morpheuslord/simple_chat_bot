# Admins

Dashboard users. Every admin has a password and a TOTP second factor.

| Action | Notes |
|---|---|
| Add | Email and a password of 12 to 256 characters. TOTP is enrolled at the new admin's first login. |
| Deactivate or reactivate | Cannot deactivate yourself or the last active admin (`409`). |
| Change password | Ends that admin's other sessions. |
| Reset TOTP | Clears the secret and ends their sessions. They enrol a new device at next login. |
| Delete | Not yourself, not the last active admin. |

```mermaid
flowchart TD
    A["Add admin"] --> B["First login"]
    B --> C["Password"]
    C --> D["Scan QR, confirm code"]
    D --> E["Active"]
    E --> F["Reset TOTP"]
    F --> B
    E --> G["Deactivate"]
    G -.-> E
```

## Good practice

- Use one account per person. Every admin action is audited with the admin's id.
- Remove people when they leave rather than just deactivating, if policy allows.
- Keep at least two admins so a lost authenticator is not a lockout.
