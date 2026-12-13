# Access and security

**Access and security**, under **System** in the menu, shows how the console is
reached, where your account is signed in, and how you sign in. Every signed-in
user can open it. Each person sees and manages only their own devices and
codes.

| Section | Who sees it | Use it to |
|---|---|---|
| Reach the console through Cloudflare | users with view access to Settings; only an owner can change it | Turn the [remote console](../getting-started/remote-console.md) on or off and test it |
| Signed-in devices | everyone | See where you are signed in and sign out other devices |
| Two-factor sign-in | everyone | Check two-factor and make recovery codes |

## Signed-in devices

Each row is one browser where your account is signed in right now:

| Column | Shows |
|---|---|
| Device | A short name from the browser, such as "Firefox on Linux". **This device** marks the browser you are using. |
| Where | **Local network** for the published dashboard port, or **Console domain** for the remote console, with the address the request came from. |
| Signed in | When that sign-in started. |
| Last active | The last request from that browser. |

### Sign out one device

Press **Sign out** on its row. That browser goes back to the sign-in page on its
next request. If you pick **This device**, the console asks first, then signs
you out here.

### Sign out everywhere else

Press **Sign out everywhere else** to end every session except the one you are
using. Do this when you lose a laptop or phone, used a shared computer, or see a
device you don't recognise. Then change your password under **Your account**.

Changing your password also signs out your other devices. Each sign-out is
recorded in [Requests](requests.md) as a security event
(`admin.auth.session_revoked` or `admin.auth.sessions_revoked`).

## Session timeouts

A session ends in two ways, whichever comes first:

| Limit | Length | What happens |
|---|---|---|
| Idle timeout | 30 minutes without a request | The next request goes to the sign-in page. |
| Absolute limit | 12 hours after you signed in | You sign in again, even if you were active the whole time. |

The **Signed-in devices** section states both limits above the table. A
session that has ended no longer appears in the list.

## Two-factor sign-in

This section shows whether two-factor is on for your account and how many
recovery codes you have left. To turn two-factor on or off, use
**Your account**. See [Two-factor sign-in](admins.md#two-factor-sign-in).

## Recovery codes

Recovery codes let you sign in if you lose the phone with your authenticator
app. You get 10 at a time, each looks like `k7m2-9xqp`, and each works once.

### Make codes

1. Set up two-factor first. Without it there is nothing to recover.
2. Under **Two-factor sign-in**, press **Make new recovery codes**.
3. Enter the current 6-digit code from your authenticator app and press
   **Make codes**.
4. Save the codes now. They are shown only once. Use **Copy codes** or
   **Download .txt**, keep them offline and away from your phone, then press
   **I have saved them**.

Making a new set replaces the old one: every old code stops working at once.

### Use a code

At the two-factor step of sign-in, choose **Use a recovery code instead** and
enter one code. It works in place of the 6-digit code and is then used up.
Using one is recorded as `admin.auth.recovery_code_used`.

When two or fewer codes are left, the console reminds you to make a new set. If
you have no codes at all, this page asks you to make some.

### No phone and no codes

Ask an owner to use **Reset two-factor** on your account under **Users**. If you
are the only owner, see
[Lost your authenticator](../getting-started/first-admin.md#lost-your-authenticator).

## Good practice

- Make recovery codes as soon as you set up two-factor, and store them in a
  password manager or on paper.
- Check **Signed-in devices** now and then, and sign out anything you don't
  recognise.
- Before you turn on the remote console, turn on
  **Require two-factor for every user** under
  [Settings](settings.md#two-factor-for-every-user).
