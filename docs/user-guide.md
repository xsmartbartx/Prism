# User guide

## Import a spreadsheet or database file

1. Go to **Datasets** and drop a file (or click to browse):
   - Excel workbooks: `.xlsx`, `.xlsm`
   - delimited text: `.csv`, `.tsv`, `.txt`
   - SQLite databases: `.sqlite`, `.sqlite3`, `.db`
   - Parquet files: `.parquet`
2. Prism analyses the file and opens **Review import**:
   - **Sheet** or **Table** — pick another worksheet (hidden sheets are marked) or, for a SQLite database, another table. Each import makes one dataset from one sheet or table; import the file again for another.
   - **Header row** — Prism skips title and note rows above the table; correct it if needed.
   - **Number & date format** — e.g. German `1.234,56` and `31.12.2026` vs US `1,234.56` and `12/31/2026`.
   - **Columns** — rename, change type (text, integer, decimal, date, true/false), set the role (dimension, measure, time, identifier, geography), or untick to skip.
3. Columns highlighted in amber need a decision: some values don't fit the proposed type. The *Evidence* column shows which.
4. Choose a **quarantine tolerance** and click **Publish dataset**.

Values such as `n/a`, `-`, `NULL` or `#N/A` become empty cells in number and date columns. Codes with leading zeros (ZIP codes, account numbers) stay text so they are not altered.

SQLite and Parquet columns already have types, but Prism still proposes and checks each column's type like any other file, so a refresh is validated the same way. From a SQLite database Prism offers ordinary tables only (views and virtual tables are not offered). Binary values (BLOBs) are not imported; the review lists the affected columns. In Parquet files, nested values (lists, structs, maps) are imported as JSON text and timestamps with a time zone are converted to UTC.

### Import from a link

Instead of a file, paste an `https://` link under the drop area on **Datasets** and click **Import from link**. Prism downloads the file and opens the same **Review import**; it works out from the content whether it is CSV, Excel, Parquet or SQLite. The dataset remembers the link, so it can be refreshed from it later (see below).

The link must lead straight to the file, and anyone with the link must be able to download it:

- **Google Sheets:** File → Share → **Publish to web**, choose the sheet and **Comma-separated values (.csv)**, and use the link it gives you.
- **OneDrive, Dropbox, GitHub and similar:** use their *download* or *raw* link, not the page that shows the file.
- An export URL from your own system (ERP, CRM, BI tool) works if it serves the file over HTTPS without a sign-in.

If the link returns a web page (usually a sign-in page) Prism says so instead of importing it. For security, links to private network addresses are refused unless your administrator has allowed them (see [Security](security.md#links)).

### Import from a PostgreSQL database

On **Datasets**, click **Connect a PostgreSQL database**, enter the server's host, port, database, user and password, and click **Show tables**. Prism lists the tables and views that account can read; pick one and click **Import table** to open the usual **Review import**. The dataset remembers the database, so it can be refreshed from it later, by hand or on a schedule (see *Refresh from a link or database* below).

- Use an account that can only read the data you want to report on. Prism reads in a read-only session in any case, never runs SQL you type, and reads one whole table or view at a time: for a subset or a join, ask your database administrator for a view.
- **Connection**: *Encrypted (require)* encrypts the connection; *verify-full* also checks the server's certificate against public authorities (managed databases such as Neon or Supabase); *Not encrypted* is for databases on your own private network.
- The password is stored encrypted on the Prism server and used only to refresh. Removing the dataset's source, or the dataset, deletes it.
- Up to one million rows per table. Binary columns are skipped, and JSON values are imported as text.
- Databases on private network addresses (an office server, say) are only reachable if your administrator has allowed private networks (see [Security](security.md#links)).

### Quarantine

Rows that don't match the column contract are not loaded and not "fixed". They appear on the dataset's **Quarantine** tab with the source row number and the reason. If more rows fail than the tolerance allows, the import stops with an explanation — a mostly broken file never becomes a mostly empty dataset.

## Refresh a dataset

Open the dataset → **Load new file**. The file is checked against the dataset's contract:

- Columns are matched by header name, so reordering columns or adding a title row is fine.
- A missing column stops the load (**drift**) — fix the file or create a new dataset.
- Every successful load becomes a new **version**; charts always show the latest version and record which version produced their numbers.

### Refresh from a link or database

A dataset imported from a link shows a **Source link** panel on its **Overview** (a **Source database** panel for a database table; everything below applies to both). To give an existing dataset a link, open **Load new file** and paste it under **Or load it from a link**.

- **Refresh now** downloads the link or reads the table again. If nothing has changed since the last version (the server says so, the bytes are identical, or the table holds the same rows in any order), nothing is loaded and the panel says **No changes**. A changed file is checked like any other refresh and becomes a new version.
- **Refresh** chooses a schedule: only when you click, every hour, every day or every week (scheduled refresh needs the Pro or Business plan). Scheduled refreshes run with the access of the person who chose the schedule; if they leave the workspace or are no longer an author, the schedule pauses until another author sets it again.
- If a refresh fails — the link is down, or the file's columns changed (drift) — the panel shows why, and the current version stays as it was. After five failures in a row a schedule pauses itself, so a broken link does not fail forever unnoticed.
- **Change** points the dataset at another link; the bin icon removes the link or database (the dataset and its versions stay). To read another table, import it as a new dataset.

Only authors, stewards and admins see a dataset's link, because a link can contain an access token.

## Data checks

On a dataset's **Overview**, **Data checks → Add check** declares a rule its rows must meet:

| Rule | Passes when |
|---|---|
| *column* is never empty | every row has a value (for text, not just spaces) |
| *column* is unique | no value appears twice (empty values are not counted) |
| *column* is within a range | every value is at least the minimum and/or at most the maximum (numbers or dates) |
| *column* is one of a list | every value is in the list (compared as text; empty values are not judged) |
| the dataset has at least N rows | there are at least N rows |

Checks run whenever a new version loads (an upload, a link or database refresh, by hand or on a schedule), when you save them, and when you click **Run now**. The card shows each check's result for the current data, with the number of failing rows and a few examples.

The datasets list marks a dataset whose current data fails a check (*1 check failing*), or whose last refresh failed (*refresh failed*). Dashboard tiles and the print view say so under each chart built on it, and the Excel export lists it on its *About* sheet, so nobody reads those numbers unaware. Share pages, seen outside the workspace, leave these notes out.

Each check either **warns** or **blocks**. A warning loads the data and shows the failure. A blocking check refuses a new version that breaks it, with the reason (*Refused by data checks: Order ID is unique (2 rows, e.g. A-1)*). Charts and dashboards then keep showing the last good version, and a scheduled refresh records the failure as it does any other. Loads are audited with the checks' outcome.

## Calculated fields

On a dataset's **Overview**, **Calculated fields → Add field** creates a column computed from the others, for example a profit, a margin, a size band or the order year. Give it a name and a formula; Prism checks the formula as you type and shows the result for the first rows. Charts, dashboard filters and click-to-filter then use it like any column, and every new version of the dataset recalculates it.

Write column names in brackets and text in single quotes:

| Formula | Gives |
|---|---|
| `[Revenue] - [Cost]` | a number |
| `ROUND(([Revenue] - [Cost]) / [Revenue] * 100, 1)` | a percentage with one decimal |
| `IF([Units] >= 10, 'Bulk', 'Single')` | text |
| `YEAR([Order Date])`, `[Order Date] + 30`, `DAYS_BETWEEN([Ordered], [Shipped])` | a year, a date, a number of days |
| `[Order Date] >= '2026-01-01' AND [Region] <> 'EU'` | true/false |
| `UPPER([Region]) & ' – ' & [Channel]` | text joined together |

Functions: `SUM`, `AVG`, `MIN`, `MAX`, `MEDIAN`, `COUNT`, `COUNTD` (see *Aggregate fields* below), `ROUND`, `ABS`, `FLOOR`, `CEIL`, `IF`, `COALESCE`, `ISEMPTY`, `YEAR`, `QUARTER`, `MONTH`, `DAY`, `WEEKDAY`, `DAYS_BETWEEN`, `UPPER`, `LOWER`, `TRIM`, `LEN`, `LEFT`, `RIGHT`, `CONTAINS`, `CONCAT`; operators `+ - * / %`, `&` (join text), `= <> < <= > >=`, `AND`, `OR`, `NOT`. Dividing by zero gives an empty value rather than an error. A field may use the fields listed above it.

A field that a chart uses cannot be removed or renamed until the chart stops using it. Only authors and above can add or change fields.

### Aggregate fields (measures)

A formula that uses `SUM`, `AVG`, `MIN`, `MAX`, `MEDIAN`, `COUNT` or `COUNTD` (count distinct) is an **aggregate field**: charts calculate it for each group they show, rather than row by row. This is how to get ratios right. A margin per region is `(SUM([Revenue]) - SUM([Cost])) / SUM([Revenue])`; averaging a per-row margin would weigh a 1 € order the same as a 10,000 € one.

| Formula | Gives, for each group |
|---|---|
| `(SUM([Revenue]) - SUM([Cost])) / SUM([Revenue]) * 100` | the true margin % |
| `SUM([Revenue]) / COUNT()` | revenue per row (order) |
| `COUNTD([Customer])` | the number of different customers |
| `SUM([Revenue]) / SUM([Units])` | the average price per unit |

Every column in an aggregate field must be inside an aggregate, and aggregates do not go inside each other. An aggregate field can use row fields and earlier aggregate fields. The preview shows its value over the whole dataset. In the chart builder they appear under **Aggregate fields** in **Values**, with the function shown as *formula*; they cannot be axes, colours or filters.

## Build a chart

From a dataset click **New chart** (or **Charts → New chart**).

- **Chart type** — bar, line, area, donut, scatter, KPI, table or pivot.
- **Suggest best chart** — picks a sensible chart for the fields you've chosen.
- **X axis / Slices** — what to compare. Date columns get a **time bucket** (day, week, month, quarter, year).
- **Values** — aggregation (sum, average, count, distinct count, min, max, median) of a column, or *Row count*.
- **Split by** — one series per value of a second column (e.g. per region).
- **Filters** — equals, ranges, *is one of*, *contains*, *is empty*…
- **Sort & limit**, **Display** (title, number format incl. currency, horizontal or stacked bars, value labels).
- **Reference lines** (bar, line and area charts): up to three dashed lines across the value axis, each a **Target** at a value you give or the **Average** of the plotted values (on a stacked chart, of the stack totals), with an optional label. An average needs a single series unless the series are stacked.

The preview is rendered live by the server exactly as it will appear in exports and share pages. **Show data** reveals the numbers behind the chart. **Save** stores the chart; **SVG** and **Data** export it. **PNG** downloads the chart as an image, and the copy button next to it puts it on the clipboard, to paste into slides, email or chat. On a dashboard, the same two buttons appear at the top right of each chart when you point at it, and the image includes the filters and selection you have applied.

### KPI comparisons

A KPI card shows one number. Pick a date field under **Over time** and a **Period** (day, week, month, quarter or year), and it shows the **latest period's** value instead, with a trend line of the periods before it.

- **Compare with** adds the change against the **previous period** or the **same period last year**, e.g. *▲ 12.4% vs Sep 2026 (162,078)*. A rise is green and a fall red; tick **Lower is better** for costs, churn or delays.
- **Leave out the current period** (on by default) ignores the period still in progress, so on 3 November a KPI by month shows October rather than three days of November.
- Values formatted as percentages change in percentage points (*▲ 2.1 pp*). If the comparison period has no data, the card says so.
- Dashboard filters apply as usual: with a date-range filter, the card shows the latest period inside the range.

### Pivot tables

A pivot lays one value out as a grid: pick a field for **Rows**, optionally one for **Columns**, and a **Value** (for example *sum of Revenue* by *Region* × *Channel*). Empty combinations show *–*.

- **Totals** adds a total for each row and column and a grand total, when they add up correctly: for sums and counts they are sums, for minimums and maximums the smallest or largest value. Averages, medians and distinct counts get no totals, because a total of those would be wrong.
- **Heat map** shades each cell by its value, darkest for the largest.
- Up to 200 rows and 20 columns are shown; a note says when there are more (filter, or swap rows and columns). Totals still include every row and column.
- On a dashboard, clicking a row filters the other charts to it.

## Dashboards

**Dashboards → New dashboard**, then **Add chart**. In edit mode choose each tile's width and reorder tiles. **Save** when done.

### Text tiles

**Add text** (in edit mode) adds a heading or a note between the charts, such as a summary of the month or what to look at first. Notes use a small Markdown subset:

| Write | Shows |
|---|---|
| `# Title`, `## Section`, `### Sub-section` | headings |
| `**bold**`, `*italic*` or `_italic_`, `` `code` `` | emphasis and code |
| lines starting with `- ` or `1. ` | bulleted or numbered lists |
| `[text](https://…)` or `[text](mailto:…)` | a link (other kinds of link show the text only) |

A blank line starts a new paragraph. Anything else, including HTML, appears as typed. A note holds up to 4,000 characters, and an empty one cannot be saved. Text tiles are shown on share and embed links and in print, and the Excel export lists them on its *About* sheet.

### Dashboard filters

In edit mode, **Filters → Add a filter** lets viewers narrow the whole dashboard at once (up to six filters):

- **Values**: viewers tick one or more values, such as regions or products. Works on text, whole-number, true/false and date fields.
- **Date range**: viewers pick a period relative to today (*Last 7, 30 or 90 days*, *This* or *Last month*, *quarter* or *year*, *Last 12 full months*), *All time*, or a *Custom range* with a from and/or to date. Works on date fields.

A date-range filter can have a **default period**, set in edit mode next to the filter (**Opens on: last month**, say). The dashboard opens on it in the app, on share links, in print and in Excel exports, so a monthly report always shows the month just ended without anyone changing it. Viewers can pick another period or *All time*; **Reset** goes back to the default. Periods are worked out from today's date (UTC) every time, and exports name both the period and its dates (*Last month (2026-10-01 to 2026-10-31)*).

A filter applies to every chart whose dataset has a field of that name. Matching ignores case and spacing, so `Region` and `region` match. A chart without the field stays unfiltered and says so (*Not filtered by Region*), so its numbers are never mistaken for the filtered slice. A filter only narrows what a chart already shows, on top of the chart's own filters.

The picked values are part of the page address, so copying the link shares the filtered view. Shared dashboard links (`/s/…`) show the same filters as a simple form; viewers can filter without signing in, and the page needs no JavaScript.

### Drill down

A bar, line or area chart can drill down. In the chart builder, under **Drill down on dashboards**, add up to four levels below the chart's axis: other fields (*Region*, then *Product*) or the same date with a finer time bucket (*by year*, then *by month*).

On a dashboard, clicking a bar or point of such a chart shows the next level for that value: the regions of the clicked channel, or the months of the clicked year. A breadcrumb above the chart shows where you are (*All · Channel › Online · by Region*); click any step to go back up. At the deepest level, a click filters the other charts as usual. The drill path is part of the page address, and print and the Excel export show the drilled view.

### Click to filter

Click a bar, a point on a line or a slice of a donut to filter the **other** charts on the dashboard to that value. No filter has to be set up first, and it works on any field. The chart you clicked keeps all its bars and highlights your choice; a chip above the charts (for example *Region: EU*) shows what is selected.

- Click the same mark again, press **Esc** or use the chip's **×** to clear it. Clicking another mark replaces the selection; hold **Shift** (or **Ctrl**/**⌘**) to add or remove values.
- On a time axis grouped by week, month, quarter or year, a click selects that whole period.
- Charts without the clicked field say *Not filtered by …*, as with dashboard filters. Click selections combine with the dashboard filters.
- The selection is in the page address too, so a copied link reproduces it. KPI cards, tables and scatter plots are not clickable, nor is a donut's *Other* slice; on a pivot table, click a row.
- With a keyboard, **Tab** moves through the bars, points and slices (on charts with up to 60 of them) and **Enter** or **Space** selects one. Screen readers announce each one with its value.

## Share

**Share** on a chart or dashboard creates a public, read-only link:

- Optional expiry (1 day to 1 year), optional **embedding** via `<iframe>` (Pro/Business).
- The link is shown once — copy it. Every view is counted.
- **Revoke** any time; revoked or expired links show "Link unavailable".
- Deleting a chart, dashboard or dataset revokes its links automatically.

Viewers of a link see the chart as displayed — not the underlying dataset.

## Export

- Dataset: **Excel** or **CSV** (up to the instance row limit).
- Chart: **SVG** image or the chart's data as Excel.

Exports neutralise spreadsheet formulas in text cells (cells beginning with `=`, `+`, `-`, `@` are prefixed with `'`) so a malicious value can't execute when opened.

### Export a dashboard

On a dashboard, with the filters and click selections you want:

- **Print** opens a print view: the dashboard's name, the filters in words, the time it was generated, and every chart in light colours laid out for paper. The print dialog opens when the charts are ready; choose *Save as PDF* to send it as a monthly report. Add `?preview` to the print view's address to look at it without the dialog.
- **Excel** downloads one workbook with a sheet per chart (its data as the chart shows it, filters applied) and an *About* sheet listing the dashboard, the time, who exported it, the filters, and any chart the filters could not apply to. Text that a spreadsheet could run as a formula is neutralised, as in every Prism export. Exports are recorded in the audit log.


### Email a dashboard on a schedule

**Email** on a dashboard sends it to a list of people every day, week or month (Pro and Business; the instance owner must have set up mail under *Settings → Email*). Choose:

- **Subject** and **Recipients**: up to 20 addresses. Each person gets their own copy, so they do not see each other.
- **Every** day, week (on a weekday) or month (on a day from 1 to 28, which every month has), **at** an hour in a **time zone**. *Every Monday at 08:00 (Europe/Warsaw)* stays at 08:00 when the clocks change.
- **Filters**: **Use the filters shown now** takes the dashboard's current filter choices. A period such as *Last month* stays relative, so each email covers the month before it was sent. Without filters, each date filter's default period applies.
- **Attach all the data as an Excel workbook**: the same workbook as **Excel** on the dashboard.

The message shows each chart's figures as the dashboard shows them: a KPI's value and its change (*Revenue · Nov 2026: 182,201 · ▲ 12.4% vs Oct 2026*), a chart's first 10 rows in its number format, text tiles, and the notes a viewer would see (a failing data check, a filter that does not apply). A button opens the dashboard with the same filters.

A report is sent with the access of the person who last saved it. If they leave the workspace or can no longer explore it, the report pauses rather than sending as them, until someone who can saves it again. **Preview** sends it to you now, without changing the schedule. The send button emails everyone at once. Each report shows when it last ran and why it failed, if it did. One refused address does not stop the others. After five failures in a row, the report pauses. Creating, changing, sending and removing reports are recorded in the audit log.

### Alerts on a KPI

**Alerts** on a saved KPI chart emails people when the number crosses a threshold (Pro and Business; mail must be set up under *Settings → Email*). The dialog shows the KPI now (*Revenue 34,865.03 in Sep 2026 · -7.6% vs Sep 2025*). Choose:

- **Alert when** its **value**, or its **change** on the period the KPI compares with (only when the KPI has **Compare with** set), **is above** or **below** a **threshold**, in the units the KPI shows: *25* for 25%, and percentage points for the change of a percentage. A fall is a negative change: *change below -10* means it fell by more than 10%.
- **Email**: up to 20 addresses. **Also email when it is back** sends a second message when the KPI returns to the right side of the threshold.

Prism checks the alert whenever the dataset's data changes (an upload, a refresh) and at least every hour, and emails once when the KPI crosses, not at every check. The email gives the value, the period, the change, and a link to the chart. Each alert shows its state: *Watching*, *Alerting* (it has crossed), *Paused*, or *Failed* with the reason. An email that could not be sent is tried again at the next check; after five failures in a row the alert pauses.

Like reports, an alert runs with the access of the person who last saved it, and pauses if they can no longer explore the workspace. Alerts are deleted with their chart. Creating, changing and removing alerts, and every alert sent, are recorded in the audit log.

## Forgot your password

On the sign-in page, click **Forgot your password?**, enter your email address and click **Email me a link**. The link lets you choose a new password once, within an hour, and signs you out on other devices. Nothing arrives? Check your spam folder, or ask a workspace admin: **Members → Reset link** sends a link too. If the sign-in page asks you to contact an admin instead, your Prism has no email set up.

## Keyboard & accessibility

All controls are reachable by keyboard; dialogs close with <kbd>Esc</kbd>. Charts include a text title and description for screen readers, every mark has a tooltip with its exact value, and colours come from a colour-blind-safe palette.
