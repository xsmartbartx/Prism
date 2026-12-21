# Selling Prism — vendor operations

Internal guide for running Prism as a product. Not shipped to customers.

## Offer

| Plan | Price | Limits | For |
|---|---|---|---|
| Community | Free | 5 users, 1 workspace, 10 datasets, 5 dashboards, 25 MB uploads, Prism branding on share pages | Evaluation, small teams, lead generation |
| Pro | $49 / instance / month, or $490 / year | 25 users, 3 workspaces, unlimited datasets/dashboards, 500 MB uploads, scheduled refresh from links, emailed reports, data alerts, embedding, API keys, white-label share pages | Departments replacing spreadsheet reporting |
| Business | $199 / instance / month, or $1,990 / year | Unlimited users/workspaces, 2 GB uploads, priority support | Multi-team or client-facing deployments |

Prices live in NEXORA (`packages/billing/src/plans.ts` and the Stripe prices it names); repeat a change in `site/index.html` and here. Limits live in `PLANS` in `server/services/licensing.py`; changing them affects every instance on upgrade; avoid lowering them for existing customers.

## Taking payment

Every payment goes through NEXORA. The customer buys Prism in the NEXORA Console, creates an API key with **Allow linking a Prism instance** and pastes it into their instance, which then reads its plan from NEXORA (see the [admin guide](admin-guide.md#plan-and-billing)). Refunds, invoices, upgrades and cancellation are handled there too. A complimentary plan is granted in NEXORA, not here.

## License keys already issued

Prism no longer sells license keys, but honors those already issued until they expire. Keep the signing key (`.secrets/license-signing-key.pem`, gitignored) in a password manager or HSM: anyone with it can mint licenses. Its public half is `VENDOR_PUBLIC_KEY` in `server/services/licensing.py`. To replace a customer's lost key, use `tools/issue_license.py issue`, run from the directory holding the signing key.

## Release process

1. Update `CHANGELOG.md` and the version in `pyproject.toml`, `server/__init__.py` and `web/package.json`.
2. `git tag v1.x.y && git push --tags` — the Release workflow publishes `ghcr.io/xsmartbartx/prism:1.x.y` (amd64 + arm64) and attaches `compose.yml`, `Caddyfile`, `env.example` to the GitHub release.
3. Customers upgrade by changing `PRISM_IMAGE` and running `docker compose pull && docker compose up -d`.

If the repository is private, customers need registry access: either publish the image to a public registry, or issue per-customer pull tokens.

## Support checklist

- Ask for: Prism version (Settings → Instance), instance ID, `docker compose logs prism --since 1h`, and the request id shown in error messages.
- Common fixes: password reset (`prism reset-password`), restore from backup (`prism restore`), certificate issues (DNS/ports 80+443 for Caddy).

## Before the first sale

- Have a lawyer review `LICENSE` (EULA): it still grants paid plans by license key and says keys are verified offline, while plans are now bought in NEXORA and read online, and publish terms, privacy notice and a support policy on the website.
- Set the security contact referenced in `docs/security.md`.
- Landing page CTAs (`site/index.html`) go to the NEXORA Console's billing page; demo requests go to hello@onenexora.com. Prices match onenexora.com/pricing (USD).
