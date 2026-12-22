# Admin guide

## Members and roles

**Members** (admins only) lists everyone in the current workspace.

| Role | Can |
|---|---|
| Viewer | Open datasets, charts and dashboards; export |
| Explorer | Viewer + build and share their own charts and dashboards |
| Author | Explorer + import files, publish and refresh datasets, edit others' charts |
| Steward | Author + certify or deprecate datasets |
| Admin | Everything, including members, invites, workspace settings |
| Auditor | Read the audit log only — cannot see data rows |

The Auditor role is deliberately separate: reviewing who did what should not require seeing the data.

### Invite people

**Invite** → email + role → **Invite**. With [email](#email) set up, Prism emails the single-use link (valid 72 hours); without it, or if sending fails, send the link shown by any channel. The person chooses their own password. Pending invites count toward the plan's seat limit.

### Reset a password

**Members → Reset link** creates a 24-hour single-use link, and emails it to the person when [email](#email) is set up (the link is still shown, in case the message does not arrive). Using it signs the person out everywhere, and re-enables a disabled account. From the server: `prism reset-link --email …` prints a link, `prism reset-password --email …` sets a password.

With email set up, people can also reset a forgotten password themselves: **Forgot your password?** on the sign-in page emails a link that works once, for an hour. A disabled account gets no link. Requests are recorded in the audit log (`self_reset.create`, `self_reset.accept`).

### Workspaces

Workspaces separate datasets, charts, dashboards, members and the audit view completely — e.g. one per department or client. Create one in **Settings → New workspace**; switch with the selector in the sidebar.

## Email

Prism can send email through an SMTP server: your email provider's (Postmark, SendGrid, Mailgun, Amazon SES, Microsoft 365, Google Workspace…) or your organisation's relay. As the instance owner, open **Settings → Email**:

- **Server**, **Port** and **Security**: usually port 587 with STARTTLS, or 465 with SSL/TLS. Note that many cloud hosts block outgoing port 25.
- **User name** and **Password**: the SMTP credentials. The password is stored encrypted, and the field shows *unchanged* until you type a new one.
- **From address** and **From name**: who the mail comes from. Use an address your provider allows you to send from, ideally on a domain with SPF and DKIM set up.

**Send test email** sends a message to you, and says what went wrong if it cannot (wrong password, refused sender, unreachable server…). **Remove** turns email off.

With email set up, **Members → Invite** and **Reset link** email the link to the person; the link is still shown, in case the message does not arrive. If sending fails, the link is kept and the reason is shown. The sign-in page also offers **Forgot your password?** (see [Reset a password](#reset-a-password)).

Explorers and above can also have a dashboard **emailed on a schedule** (Pro and Business; see the user guide). The Prism process checks every 30 seconds for reports that are due, sends them with the access of the person who saved each one, and records every send and failure in the audit log (`report.send`, `report.failed`). A report pauses after five failures in a row, or when its owner can no longer explore the workspace. Each recipient gets a separate message, from the address set here.

They can also set **alerts** on a KPI chart (Pro and Business): an email when the number goes above or below a threshold, and optionally when it is back. The same 30-second round checks each alert when its dataset's data changes, and at least hourly, with the access of the person who saved it. Alerts sent and failures are audited (`alert.triggered`, `alert.recovered`, `alert.failed`); an alert pauses after five failures in a row, or when its owner can no longer explore the workspace.

Prism refuses mail servers on loopback, link-local (cloud metadata) and multicast addresses, and allows private networks, for an internal relay.

## Certification

Stewards mark datasets **Certified** (requires a description) or **Deprecated**. Certified datasets are listed first so people find the trusted version.

## Plan and billing

Pro and Business are bought in the NEXORA Console; Prism itself takes no payments. **Settings → Plan & billing** shows the plan, usage against limits, the instance ID and the link to NEXORA.

To put the instance on a paid plan:

1. In the [NEXORA Console](https://console.onenexora.com/billing), buy Prism Pro or Business for your organization.
2. Under **API keys**, create a key with **Allow linking a Prism instance** ticked.
3. In Prism, the instance owner (first account) pastes it under **Settings → Plan & billing** and clicks **Link instance**, or sets `PRISM_NEXORA_API_KEY` on the server (which then takes precedence).

After that:

- Prism reads the plan about once an hour. After buying or changing a plan, **Check plan now** reads it at once. The check runs with the scheduler, so keep `PRISM_SCHEDULER` on in one process.
- Prism sends NEXORA the API key and nothing else, to `api.onenexora.com` over HTTPS. The server must be able to reach it. The pasted key is encrypted at rest. An instance that is not linked contacts nobody.
- If NEXORA cannot be reached, the last plan stays on until 14 days after the paid period ends, or after the last successful check if that is later.
- When the plan ends, Community limits apply. **No data is deleted**: existing datasets and dashboards stay readable; creating beyond the limits is blocked, embeds and API keys stop working, and share pages show Prism branding again.

License keys are no longer sold. One that was already issued keeps working until it expires (plus 14 days), pasted under **I already have a license key** or set as `PRISM_LICENSE_KEY`. It verifies offline. While the instance is linked, the NEXORA plan applies instead.

## Links and scheduled refresh

Authors can import a dataset from an `https://` link or a PostgreSQL table and refresh it from there on a schedule (Pro and Business). The Prism process checks every 30 seconds for refreshes that are due and runs them with the access of the author who set the schedule. Server settings:

| Variable | Default | Effect |
|---|---|---|
| `PRISM_LINK_IMPORTS` | `true` | `false` turns off importing and refreshing from links and databases (emailed reports and alerts still run) |
| `PRISM_LINK_ALLOW_PRIVATE` | `false` | `true` lets links and database connections reach private network addresses, e.g. an intranet file server or an office database. Loopback and cloud metadata addresses stay refused |
| `PRISM_LINK_TIMEOUT_S` | `60` | Time limit for one download, redirects included |
| `PRISM_SCHEDULER` | `true` | `false` stops this process running scheduled refreshes, data alerts and emailed reports (for example on a second replica sharing the database; all are leased, so running it on several is also safe) |

Each failed refresh is in the audit log (`dataset.refresh_failed`, or `dataset.drift` when the columns changed). See [Security → Links](security.md#links) for how downloads are protected.

## API keys

**API keys** (explorers and above, Pro/Business) create personal keys that act as the user in the current workspace. They're shown once and stored hashed. Admins see and can revoke all keys in the workspace.

## Audit log

**Audit log** (admins, auditors) shows every sign-in failure, import, publish, refresh, drift, chart/dashboard change, share, export, role change and plan change, with actor and IP. Click an event for full details, including the dataset version and content hashes behind a chart.

Each event stores the hash of the previous one. The banner at the top re-verifies the whole chain: if any row was edited or deleted in the database, it reports where the chain breaks.
