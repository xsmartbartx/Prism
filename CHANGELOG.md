# Changelog

## 1.24.2 — 2026-12-29

- The NEXORA menu and footer list OmniFlow, and "Open Linegist" goes straight to the app.

## 1.24.1 — 2026-12-24

- Continue with NEXORA completes only in the browser that started it: a 10-minute cookie holds a random state that the link must repeat. The NEXORA account app must pass `state` through before this version is deployed. `PRISM_NEXORA_SIGN_IN_URL` sets where the sign-in starts.

## 1.24.0 — 2026-12-21

- Plans are bought in NEXORA. The instance owner links Prism to a NEXORA organization under **Settings → Plan & billing** with an API key from the NEXORA Console (or `PRISM_NEXORA_API_KEY` on the server), and the instance runs on the plan bought there. Prism reads the plan when it is linked, about once an hour, and on **Check plan now**, sending only the key, over HTTPS to a checked public address without following redirects. The pasted key is encrypted at rest and never shown again. If NEXORA cannot be reached, the last plan stays on until 14 days after the paid period (or the last successful check, if later). Linking, unlinking and plan changes are audited (`license.link`, `license.unlink`, `license.plan`). An instance that is not linked is on Community and contacts nobody.
- License keys are no longer sold. Keys already issued keep working until they expire; while an instance is linked, the NEXORA plan applies instead.

## 1.23.1 — 2026-12-22

- The signed-in pages carry the NEXORA top bar and share the look of the NEXORA Console: a header with the workspace, you and **Sign out**, the menu down the left side (behind a button on narrow screens), and NEXORA colours in light and dark.
- One theme switch, in the top bar, for all of NEXORA. Prism's own theme button is gone, and charts are redrawn when the theme changes.
- Accessibility: labels on the chart builder's and members' selects, tables you can scroll from the keyboard, stronger contrast on column type badges, and no sideways scrolling on narrow phones.

## 1.23.0 — 2026-12-21

- Continue with NEXORA: with `PRISM_NEXORA_SSO_SECRET` set, the sign-in page offers **Continue with NEXORA**. The NEXORA account app sends signed-in NEXORA users back with a two-minute, one-time link (HS256, audience `prism`). Prism signs in the active account with the same email and links it to that NEXORA account; from then on the link follows the NEXORA account, even if its email changes. Prism never creates accounts this way: someone without an account is told to ask a workspace admin for an invite. An account linked to one NEXORA user cannot be reached by another, refused links count toward the sign-in limiter, and links and refusals are audited (`auth.nexora_linked`, `auth.login_failed`). Passwords keep working as the way in if NEXORA is unavailable. Adds migration `0009`.

## 1.22.0 — 2026-12-16

- The sign-in pages carry the NEXORA top bar and footer.

## 1.21.0 — 2026-12-12

- Data alerts: **Alerts** on a saved KPI chart emails up to 20 people when the KPI goes above or below a threshold, by its value or by its change on the period it compares with (Pro and Business, once mail is set up under **Settings → Email**). Thresholds are in the units shown (25 for 25%, percentage points for the change of a percentage). Prism checks each alert when its dataset's data changes and at least hourly, emails once when the KPI crosses, and, if asked, once more when it is back. The email gives the value, period and change, and links to the chart. An alert runs with the access of the person who last saved it, pauses if they can no longer explore the workspace or after five failures in a row, and is deleted with its chart. Changes and alerts sent are audited. Adds migration `0008`.

## 1.20.0 — 2026-12-11

- Password reset by email: with email set up, **Forgot your password?** on the sign-in page emails a link to choose a new password. The link works once, for an hour, and signs the account out everywhere else. The answer is the same whether or not an account uses the address, and the email is sent after the answer, so the page never reveals which addresses have accounts; requests are limited to 5 an hour per address and per client. Asking again voids the earlier link, setting a password voids every other reset link, and a disabled account is never sent a link or reopened by one. Requests and resets are audited (`self_reset.create`, `self_reset.accept`). An admin's **Members → Reset link** is now emailed too (still shown to copy), and reset links no longer appear under *Pending invitations*. Without email, the sign-in page still says to ask an admin.

## 1.19.0 — 2026-12-11

- Emailed reports: **Email** on a dashboard sends it to up to 20 people every day, week or month, at an hour in their time zone (Pro and Business, once mail is set up under **Settings → Email**). Each email shows the dashboard's figures as the dashboard does: a KPI's value and change, each chart's first 10 rows in its number format, text tiles, and data-health notes. A button opens the dashboard with the same filters, and the Excel workbook can be attached. Filters are kept as chosen, so *Last month* stays relative. A report is sent with the access of the person who last saved it, and pauses if they can no longer explore the workspace, or after five failures in a row. **Preview** sends it to you; the send button emails everyone now. Each recipient gets a separate message. Sends and failures are audited. Adds migration `0007`.

## 1.18.0 — 2026-12-10

- Email: the instance owner can set an SMTP server under **Settings → Email** (host, port, STARTTLS / SSL/TLS / none, user name, password, From address and name), check it with **Send test email**, and remove it. Invitations are then emailed to the person, with the link still shown to copy; if sending fails, the invitation stands and the reason is shown. The password is encrypted at rest with the instance key. Before connecting, Prism checks the server's address, as it does for link imports: loopback, link-local (cloud metadata) and multicast addresses are refused, private networks are allowed for internal relays, and the connection is pinned to the checked address with TLS verified for the host name. Settings changes and test messages are audited. This is the groundwork for scheduled reports by email.

## 1.17.0 — 2026-12-08

- Drill-down on dashboards: a bar, line or area chart can have a drill path of up to four levels below its axis, either other fields (*Channel → Region → Product*) or the same date at a finer bucket (*Order Date by year → by month → by day*). On a dashboard, clicking a mark shows the next level for that value; a breadcrumb above the chart (*All · Channel › Online › APAC · by Order Date*) steps back. At the deepest level a click filters the other charts as before. The path is part of the page address, so a link reproduces it, and print and Excel exports show the drilled view, with the path noted on the *About* sheet. Set it in the chart builder under **Drill down on dashboards**.

## 1.16.0 — 2026-12-07

- Chart images: **PNG** on a chart's page, and a download button on each dashboard tile (shown on hover), save the chart as a PNG at twice the chart's own size (1600×800 for an 800×400 chart, however large it is shown), as filtered: with the tile's dashboard filters, and its click selection highlighted as on screen. A copy button puts the same image on the clipboard to paste into slides, email or chat (where the browser allows it; otherwise it says so and the download works instead).

## 1.15.0 — 2026-12-03

- Data health warnings: when a dataset's current data fails a data check (set to warn), or its last scheduled or manual refresh from a link or database failed, viewers are told where they look at the numbers. The datasets list shows *n checks failing* and *refresh failed* badges; dashboard tiles and the print view carry a note under the chart (*Sales fails 1 data check: Revenue is never empty*, *The last refresh of Sales failed (2 times in a row); the data may be out of date*); and the Excel export lists the notes on its *About* sheet. Share pages, seen outside the workspace, do not show them.

## 1.14.0 — 2026-12-03

- Reference lines: bar, line and area charts can show up to three dashed lines across the value axis, each a **Target** (a fixed value, such as a monthly goal or a limit) or the **Average** of the plotted values (of the stack totals on a stacked chart), with an optional label (*Q4 goal: 300,000*). The axis widens so a line always shows, unless the chart fixes its own axis range. Lines appear wherever the chart renders: the builder, dashboards, share pages, print and SVG export.

## 1.13.0 — 2026-12-02

- Data checks: on a dataset's Overview, authors declare rules its rows must meet: a column *is never empty*, *is unique*, *is within a range* (numbers or dates), *is one of* a list of values, or the dataset *has at least N rows*. Checks run on every new version (upload, link or database refresh), when they are saved, and on **Run now**, and the dataset shows each one's result with the number of failing rows and examples. A check can **warn** (the data loads and the failure is shown) or **block**: a new version that breaks a blocking check is refused with the reason, so charts and dashboards keep showing the last good data, and a scheduled refresh records the failure like any other. Results are kept on each version and loads are audited with them. Adds migration `0006`.

## 1.12.0 — 2026-11-30

- Text tiles on dashboards: **Add text** places a heading or a note between the charts, for the commentary a report needs (*Revenue fell 7% after the price change*). Write in a small Markdown subset: `#` headings, **bold**, *italic*, `code`, bulleted and numbered lists, and links to `https://` and `mailto:` addresses. Text tiles appear in the app, on share and embed pages, in print, and on the *About* sheet of Excel exports. No HTML is ever passed through: the app builds the note from elements and share pages escape everything, so a note cannot carry markup or script.

## 1.11.0 — 2026-11-28

- Relative date ranges on dashboards: a date-range filter offers *Last 7, 30 or 90 days*, *This* or *Last month*, *quarter* or *year*, *Last 12 full months*, *All time* or a *Custom range*. Periods are worked out from today each time the dashboard is opened, so a link to *Last month* always shows last month. Authors can give a date filter a default period (**Opens on: last month**), which applies in the app, on share pages, in print and in Excel exports until a viewer picks something else; **Reset** returns to it. Exports name the period and its dates.

## 1.10.0 — 2026-11-27

- KPI comparisons: give a KPI card a date field (**Over time**) and a **Period** (day to year), and it shows the latest period's value with a trend line, and with **Compare with** its change against the previous period or the same period a year earlier (for example *Revenue · Oct 2026 · 182,201 · ▲ 12.4% vs Sep 2026*). Rises show green and falls red, or the other way round with **Lower is better**. The period still in progress is left out by default, so a month that has just begun is not shown as a fall. Changes of percentages are told in percentage points, a missing comparison period is said rather than skipped over, and screen readers hear the comparison in words.

## 1.9.0 — 2026-11-24

- Pivot tables: a **Pivot** chart type lays one value out as a grid, with a field down the rows and, optionally, another across the columns (for example revenue by region × channel). Rows and columns get totals when they add up correctly (sums, counts, minimums and maximums) and none for averages, medians or distinct counts, where a total would mislead; **Totals** turns them off. **Heat map** shades each cell by its value. Clicking a row on a dashboard filters the other charts to it. Up to 200 rows and 20 columns are shown, with a note when there are more.
- Chart builder: a sort on a field the chart no longer shows (for example after changing the x axis) is dropped instead of failing the preview.
- Security: web dependency updates clear all open Dependabot alerts. React Router 6.28 → 7.18 fixes open redirects (including via backslash paths in links and navigation) and a constructor injection in error deserialisation; Vite 5.4 → 6.4 (with esbuild 0.25) fixes development-server file-access and cross-origin issues. `npm audit` reports no vulnerabilities. No changes to how Prism works.

## 1.8.0 — 2026-11-23

- Dashboard export: **Print** opens a paper-ready view of the dashboard (name, filters in words, generation time, every chart in light colours) and the browser's print dialog, for printing or saving as PDF; **Excel** downloads a workbook with a sheet per chart, filters and click selections applied, and an *About* sheet summarising the dashboard, time, exporter, filters and any chart they could not apply to. Sheet names are made Excel-safe and unique; formula injection is neutralised; exports are audited.

## 1.7.0 — 2026-11-20

- Aggregate fields: calculated fields can use `SUM`, `AVG`, `MIN`, `MAX`, `MEDIAN`, `COUNT` and `COUNTD`, which makes them measures that charts calculate for each group, e.g. the true margin `(SUM([Revenue]) - SUM([Cost])) / SUM([Revenue])` rather than an average of per-row margins. They appear under **Aggregate fields** in the chart builder's Values (function *formula*, `"value"` in the API), can use row fields and earlier aggregate fields, and preview their value over the whole dataset. Every column must be inside an aggregate, and aggregates do not nest.

## 1.6.0 — 2026-11-19

- Calculated fields: on a dataset's Overview, add columns computed from the others with spreadsheet-like formulas (`[Revenue] - [Cost]`, `IF([Units] >= 10, 'Bulk', 'Single')`, `YEAR([Order Date])`), checked as you type with a preview of the first rows. Charts, dashboard filters and click-to-filter use them like any column. Formulas are parsed and type-checked by Prism's own grammar (bracketed columns, a fixed function list, bound literal values) and never reach SQL as text; division by zero gives an empty value. A field a chart uses cannot be removed. Adds migration `0005`.

## 1.5.0 — 2026-11-19

- PostgreSQL sources: **Datasets → Connect a PostgreSQL database** lists the tables and views an account can read and imports one through the usual review. The dataset can then be refreshed from the database by hand or on a schedule, like a link: unchanged rows (in any order) make no new version, and changes go through the contract and drift checks. Connections follow the link address rules (no internal, loopback or metadata addresses; private networks only when allowed), run in read-only sessions with timeouts, read whole tables only (no user SQL, up to one million rows), and keep the password encrypted on the dataset's source. Adds migration `0004`.

- Image builds compile the web UI once, on the build machine's own platform, instead of once per target platform under emulation. Release builds are faster and no longer hang in the arm64 `npm ci` step; the release job also fails after 30 minutes instead of waiting for GitHub's 6-hour limit.

## 1.4.0 — 2026-11-19

- Click to filter on dashboards: clicking a bar, line point or donut slice filters the other charts on the dashboard to that value (on any field, no filter set up needed). The clicked chart keeps its bars and highlights the choice; a chip shows the selection, and Esc, a second click or × clears it. Shift/Ctrl/⌘-click selects several values; on a time axis grouped by week, month, quarter or year a click selects the whole period. The selection is part of the page address, combines with dashboard filters, and is applied as bound parameters like any filter.
- Charts whose query groups the category axis by time now label it by that grain even when the saved view did not say so (charts made through the API).

## 1.3.0 — 2026-11-18

- Import from a link: paste an `https://` link to a CSV, Excel, Parquet or SQLite file (a published Google Sheet, a raw GitHub file, an export URL) and Prism downloads it into the usual review. The dataset remembers the link: **Refresh now** downloads it again, and a schedule (every hour, day or week; Pro and Business) keeps it current. An unchanged file (`304 Not Modified`, or identical bytes) makes no new version; a changed one goes through the same contract and drift checks as an upload. Failures are shown on the dataset and audited, and a schedule pauses after five in a row or when its owner loses access.
- Downloads are protected against server-side request forgery: https only, every address of every hop (redirects included) must be public, the connection is pinned to the checked address with TLS verified for the host name, plus size and time limits. `PRISM_LINK_ALLOW_PRIVATE` opts in to intranet addresses; loopback and cloud metadata addresses are always refused. `PRISM_LINK_IMPORTS=false` turns the feature off.
- Adds migration `0003` (a `dataset_links` table and `imports.source_url`).

## 1.2.0 — 2026-11-18

- Dashboard filters: authors add up to six filters (a list of values, or a date range) and viewers narrow every chart that has the field at once. Fields match across datasets ignoring case and spacing; a chart without the field says it is not filtered. Selections live in the page address, so links keep them, and shared dashboard links offer the same filters as a plain form with no JavaScript. Filters are bound parameters ANDed onto each chart's own query, so they can only narrow what a chart shows. Adds migration `0002` (a `filters` column on dashboards).

## 1.1.0 — 2026-11-18

- Import SQLite databases (`.sqlite`, `.sqlite3`, `.db`) and Parquet files (`.parquet`). A database's tables appear in the review's table picker, and the dataset is named after the table. Both go through the same type proposal, review, versioning and refresh as spreadsheets. Uploaded databases are opened in memory, read-only and hardened: only ordinary tables are offered, nothing runs through a view or trigger, and each read has a time limit. BLOB values are skipped with a warning; Parquet nested values become JSON text and zoned timestamps become UTC.
- NEXORA host stack generates its own secrets: a one-shot `init-secrets` service writes a random database password into a private volume (Postgres reads it as a file, Prism through a libpq passfile), and Prism keeps generating its secret key in its data volume. No secrets file is needed on the host.

## 1.0.1 — 2026-11-04

- Hosting on the NEXORA platform: `deploy/nexora/compose.yml` (compose project `prism`, PostgreSQL 16, published image, no host ports; served by the shared edge Caddy).
- `prism create-admin --random-password` and `prism reset-link --email …` hand an account over with a single-use link, so no password is ever chosen for someone or sent.
- Fix: `PRISM_FORWARDED_ALLOW_IPS` was never read, so behind the bundled proxy every request looked like it came from the proxy and failed sign-ins shared one rate-limit bucket. It is now honoured, and `PRISM_CLIENT_IP_HEADER` (e.g. `CF-Connecting-IP`) names the real client behind a CDN.
- `PRISM_DATABASE_PASSWORD` is escaped into the database URL, so the Postgres password may contain any character; both compose files use it.
- Fix: accepting an admin-issued password-reset link now re-enables a disabled account.
- Landing page: contact hello@onenexora.com and USD prices, matching onenexora.com/pricing.
- Security hardening from the SonarCloud review: hash-locked, wheel-only dependency installs; actions pinned to commit SHAs; npm without lifecycle scripts; vendor license tool confined to its working directory.

## 1.0.0 — 2026-11-04

First commercial release.

### Product
- Web application: first-run setup, sign-in, workspaces, light/dark themes, responsive layout.
- Import of Excel (`.xlsx`, `.xlsm`) and delimited text with header-row, locale and type detection; human review of ambiguous columns; quarantine with tolerance gate.
- Versioned datasets stored as Parquet; refresh with header-name matching and drift detection; profiling; certification.
- Chart builder with live server-side rendering: bar (vertical/horizontal, grouped/stacked), line, area, donut, scatter, KPI, table; time buckets, filters, sort, number/currency formats; recommendations.
- Dashboards; public share links and embeds with expiry, revocation and view counts.
- CSV/XLSX/SVG export with formula-injection protection.
- Members, roles (viewer, explorer, author, steward, admin, auditor), invite and reset links without SMTP, personal API keys.
- Tamper-evident audit log with integrity verification.
- Offline license keys with Community, Pro and Business plans.

### Platform
- REST API with OpenAPI docs; DuckDB query engine with sandboxed, parameterised execution.
- SQLite or PostgreSQL metadata store with Alembic migrations.
- Docker image (non-root, read-only), Compose deployment with automatic HTTPS (Caddy), daily backups, DB-agnostic backup/restore.
- CI for lint, types, tests (SQLite and PostgreSQL), UI build and container smoke test; tagged releases publish multi-arch images.
