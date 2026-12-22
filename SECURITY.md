# Security policy

Simple Chat Bot runs on the open internet and handles provider keys, admin
accounts and visitor messages, so security reports are welcome and taken
seriously. Thank you for helping keep its users safe.

## Supported versions

Security fixes go into the latest release line only.

| Version | Supported |
| ------- | --------- |
| 1.0.x   | Yes       |
| < 1.0   | No        |

If you run an older version, upgrade to the latest 1.0.x release first and
check whether the problem is still there. The
[upgrade guide](docs/operations/upgrades.md) covers the steps.

## Reporting a vulnerability privately

Please don't report vulnerabilities in public issues, pull requests,
discussions or social media. Report them privately through GitHub instead:

1. Open the repository's **Security** tab.
2. Choose **Report a vulnerability**, or go straight to
   <https://github.com/morpheuslord/simple_chat_bot/security/advisories/new>.
3. Fill in the form and submit it.

Only the maintainer and you can see the report. GitHub keeps the whole
conversation, any fix and the final advisory in one private place, and can
assign a CVE when the advisory is published.

## What to include

A good report lets the issue be confirmed quickly. Where you can, include:

- The affected component: `api-public`, `api-admin`, `worker`, the dashboard,
  the embeddable widget or the Docker Compose deployment.
- The version or commit you tested, and how it was deployed.
- What an attacker can do and what they need first (for example, an admin
  account, an allowed embed origin or network access to the host).
- Clear steps to reproduce, with requests, payloads or a small proof of
  concept.
- Any logs, screenshots or request IDs that help, with secrets removed.
- A suggested fix, if you have one.

## What to expect

- **Acknowledgement** within 3 working days.
- **A first assessment** (confirmed, needs more information, or not a
  vulnerability) within 10 working days.
- **Progress updates** in the private report at least every 2 weeks until
  it's resolved.
- **A fix and a published advisory** as soon as a patched release is out.
  The aim is 90 days or less from the report, sooner for critical issues.

You're credited in the advisory and the changelog unless you'd rather stay
anonymous. Please give a reasonable time to ship a fix before you disclose
anything publicly.

## Scope

In scope: the code in this repository, the published container images and the
default configuration in `deploy/`.

Out of scope:

- Vulnerabilities in third-party services such as Cloudflare or AI
  providers. Report those to the vendor.
- Known vulnerabilities in dependencies that have no fix upstream yet. These
  are tracked by the CI dependency audits. A report is still welcome if you can
  show that Simple Chat Bot actually reaches the vulnerable code.
- Problems that need an already compromised host, a deliberately weakened
  configuration, or physical access.
- Denial of service through sheer traffic volume, and social engineering.

## Testing responsibly

Good-faith research that follows this policy is welcome. Test only against
your own installation, never against someone else's deployment, and don't
access, change or delete other people's data.

## How the project stays secure

The [security model](README.md#security-model) and the
[threat model](docs/concepts/threat-model.md) explain the design. Every change
runs linting, type checks, tests, `pip-audit` and `npm audit` in CI, and
release images are scanned before they're published.
