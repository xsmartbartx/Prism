"""Import-detection benchmark: messy files with a known right answer.

Prism's promise is "imports that don't lie": it either reads a column correctly, asks a
person, or keeps the text as it is. It must never turn a value into a different value
without saying so. This benchmark measures exactly that on a labelled corpus.

Each file in ``CORPUS`` is generated from a seeded random source, so the bytes are the same
on every run. For every file we know the delimiter, the header row and, for every column,
the type and (for dates) the day/month order a person would choose. ``run()`` passes the
bytes through the same functions the import endpoint uses (``read_delimited`` then
``build_proposal``) and sorts every column into one of four outcomes:

* ``correct``      the proposed type (and date order) is the right one, with no flag;
* ``flagged``      the column, or the whole proposal, carries a warning on the review
                   screen, so the person publishing sees it; Prism does not pick for them;
* ``kept_as_text`` a numeric or date column proposed as text: nothing is altered, but the
                   column is less useful until someone changes its type;
* ``silent_error`` a wrong type or date order with no flag: values would change meaning
                   without anyone being asked.

``python -m tools.import_benchmark`` writes ``docs/import-benchmark.md``; ``--check`` fails
when that report is out of date. ``tests/unit/test_import_benchmark.py`` pins the results.
This measures one heuristic on synthetic files built to look like real exports. It is not a
claim about every file a customer will upload.
"""

# ruff: noqa: E501  (the report is prose)
from __future__ import annotations

import argparse
import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from data.connectors import read_delimited
from data.detection.proposal import ColumnProposal, build_proposal

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "import-benchmark.md"
ROWS = 40

Gen = Callable[[random.Random, int], str]


# ----------------------------------------------------------------------
# Value generators
# ----------------------------------------------------------------------


def _int(lo: int, hi: int) -> Gen:
    return lambda r, _i: str(r.randint(lo, hi))


def _seq(start: int) -> Gen:
    return lambda _r, i: str(start + i)


def _float_en(lo: float, hi: float, thousands: bool = False) -> Gen:
    def g(r: random.Random, _i: int) -> str:
        v = r.uniform(lo, hi)
        return f"{v:,.2f}" if thousands else f"{v:.2f}"

    return g


def _float_de(lo: float, hi: float, thousands: bool = True) -> Gen:
    def g(r: random.Random, _i: int) -> str:
        s = f"{r.uniform(lo, hi):,.2f}" if thousands else f"{r.uniform(lo, hi):.2f}"
        return s.replace(",", "_").replace(".", ",").replace("_", ".")

    return g


def _date(fmt: str, small_days: bool = False) -> Gen:
    def g(r: random.Random, _i: int) -> str:
        y, m = r.randint(2022, 2026), r.randint(1, 12)
        d = r.randint(1, 12 if small_days else 28)
        return (
            fmt.replace("YYYY", f"{y}")
            .replace("MM", f"{m:02d}")
            .replace("DD", f"{d:02d}")
            .replace("M", str(m))
            .replace("D", str(d))
        )

    return g


def _choice(*options: str) -> Gen:
    return lambda r, _i: r.choice(options)


def _code(prefix: str, digits: int) -> Gen:
    return lambda r, _i: f"{prefix}{r.randint(0, 10**digits - 1):0{digits}d}"


def _nulls(gen: Gen, rate: float, *tokens: str) -> Gen:
    def g(r: random.Random, i: int) -> str:
        return r.choice(tokens) if r.random() < rate else gen(r, i)

    return g


def _mixed(gen: Gen, rate: float, *junk: str) -> Gen:
    """A column a person must look at: mostly one type, some values that are not."""

    def g(r: random.Random, i: int) -> str:
        return r.choice(junk) if r.random() < rate else gen(r, i)

    return g


NAMES = _choice("Anna", "Bartek", "Chloé", "Dmitri", "Eve", "Farah", "Gustavo", "Hana")
CITIES = _choice("Warszawa", "Kraków", "Berlin", "München", "Paris", "Lyon", "Austin", "Leeds")
PRODUCTS = _choice("Widget", "Gadget", "Gizmo", "Doohickey", "Sprocket")


# ----------------------------------------------------------------------
# Corpus
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class Col:
    name: str
    gen: Gen
    type: str  # the type a person would choose: integer, float, date, boolean, string
    order: str | None = None  # for dates: "dmy" or "mdy" when the text order matters
    review: bool = False  # True when a person must look (mixed values): flagged is correct


@dataclass(frozen=True)
class FileSpec:
    name: str
    description: str
    columns: list[Col]
    delimiter: str = ","
    title_rows: list[str] = field(default_factory=list)
    encoding: str = "utf-8"
    seed: int = 0

    def render(self) -> bytes:
        r = random.Random(f"{self.name}:{self.seed}")
        d = self.delimiter

        def line(cells: list[str]) -> str:
            out = []
            for c in cells:
                if d in c or '"' in c or "\n" in c:
                    c = '"' + c.replace('"', '""') + '"'
                out.append(c)
            return d.join(out)

        lines = [*self.title_rows]
        if self.title_rows:
            lines.append("")
        lines.append(line([c.name for c in self.columns]))
        for i in range(ROWS):
            lines.append(line([c.gen(r, i) for c in self.columns]))
        text = "\r\n".join(lines) + "\r\n"
        if self.encoding == "utf-8-sig":
            return text.encode("utf-8-sig")
        return text.encode(self.encoding)

    @property
    def header_row(self) -> int:
        return len(self.title_rows) + (1 if self.title_rows else 0)


CORPUS: list[FileSpec] = [
    FileSpec(
        "sales-en",
        "plain US export",
        [
            Col("Order ID", _seq(10001), "integer"),
            Col("Customer", NAMES, "string"),
            Col("Order Date", _date("YYYY-MM-DD"), "date"),
            Col("Quantity", _int(1, 40), "integer"),
            Col("Revenue", _float_en(10, 900), "float"),
            Col("Paid", _choice("true", "false"), "boolean"),
        ],
    ),
    FileSpec(
        "sales-en-thousands",
        "thousands separators and US dates",
        [
            Col("Region", CITIES, "string"),
            Col("Date", _date("MM/DD/YYYY"), "date", order="mdy"),
            Col("Revenue", _float_en(1000, 90000, thousands=True), "float"),
            Col("Units", _int(1, 500), "integer"),
        ],
    ),
    FileSpec(
        "umsatz-de",
        "German export: semicolons, decimal comma, dotted dates",
        [
            Col("Region", CITIES, "string"),
            Col("Monat", _date("DD.MM.YYYY"), "date", order="dmy"),
            Col("Umsatz", _float_de(1000, 90000), "float"),
            Col("Menge", _int(1, 400), "integer"),
        ],
        delimiter=";",
    ),
    FileSpec(
        "sprzedaz-pl",
        "Polish export from Excel: BOM, semicolons, decimal comma without thousands",
        [
            Col("Miasto", CITIES, "string"),
            Col("Data", _date("DD.MM.YYYY"), "date", order="dmy"),
            Col("Kwota", _float_de(5, 900, thousands=False), "float"),
            Col("Sztuk", _int(1, 90), "integer"),
        ],
        delimiter=";",
        encoding="utf-8-sig",
    ),
    FileSpec(
        "uk-report",
        "UK report with day-first slash dates and title rows",
        [
            Col("Branch", CITIES, "string"),
            Col("Week ending", _date("DD/MM/YYYY"), "date", order="dmy"),
            Col("Takings", _float_en(100, 9000), "float"),
        ],
        title_rows=["Weekly takings report", "Generated by Till v4"],
    ),
    FileSpec(
        "us-ambiguous-dates",
        "US slash dates where every day is 12 or less",
        [
            Col("Store", CITIES, "string"),
            Col("Date", _date("MM/DD/YYYY", small_days=True), "date", order="mdy"),
            Col("Sales", _float_en(10, 900), "float"),
        ],
    ),
    FileSpec(
        "uk-ambiguous-dates",
        "UK slash dates where every day is 12 or less",
        [
            Col("Store", CITIES, "string"),
            Col("Date", _date("DD/MM/YYYY", small_days=True), "date", order="dmy"),
            Col("Sales", _float_en(10, 900), "float"),
        ],
    ),
    FileSpec(
        "codes",
        "codes with leading zeros next to real numbers",
        [
            Col("ZIP", _code("", 5), "string"),
            Col("Account", _code("00", 8), "string"),
            Col("SKU", _code("SKU-", 4), "string"),
            Col("Stock", _int(0, 900), "integer"),
        ],
    ),
    FileSpec(
        "nulls",
        "the usual ways of writing 'no value'",
        [
            Col("Name", NAMES, "string"),
            Col("Score", _nulls(_int(0, 100), 0.2, "N/A", "", "-", "null"), "integer"),
            Col("Amount", _nulls(_float_en(1, 99), 0.15, "#N/A", "", "n/a"), "float"),
            Col("Joined", _nulls(_date("YYYY-MM-DD"), 0.2, "", "NULL"), "date"),
        ],
    ),
    FileSpec(
        "mixed",
        "columns a person must look at",
        [
            Col("Item", PRODUCTS, "string"),
            Col("Qty", _mixed(_int(1, 50), 0.1, "lots", "few", "TBD"), "integer", review=True),
            Col("Price", _mixed(_float_en(1, 99), 0.1, "free", "call us"), "float", review=True),
            Col("Due", _mixed(_date("YYYY-MM-DD"), 0.1, "ASAP", "next week"), "date", review=True),
        ],
    ),
    FileSpec(
        "tsv",
        "tab-separated with yes/no flags",
        [
            Col("user_id", _seq(1), "integer"),
            Col("email_verified", _choice("yes", "no"), "boolean"),
            Col("signup", _date("YYYY-MM-DD"), "date"),
            Col("plan", _choice("free", "pro", "team"), "string"),
        ],
        delimiter="\t",
    ),
    FileSpec(
        "pipe",
        "pipe-separated legacy export",
        [
            Col("CODE", _code("A", 3), "string"),
            Col("DESC", PRODUCTS, "string"),
            Col("QTY", _int(0, 99), "integer"),
            Col("PRICE", _float_en(0, 99), "float"),
        ],
        delimiter="|",
    ),
    FileSpec(
        "cp1252",
        "Windows-1252 encoded text with accented names",
        [
            Col("Ville", _choice("Orléans", "Besançon", "Nîmes", "Créteil"), "string"),
            Col("Population", _int(10000, 300000), "integer"),
        ],
        delimiter=";",
        encoding="cp1252",
    ),
    FileSpec(
        "long-dates",
        "spelled-out month names",
        [
            Col("Event", PRODUCTS, "string"),
            Col("When", _choice("March 3, 2026", "April 11, 2025", "December 24, 2024"), "date"),
            Col("Seats", _int(10, 400), "integer"),
        ],
    ),
    FileSpec(
        "years",
        "a year column and a percentage-like float",
        [
            Col("Year", _int(2000, 2026), "integer"),
            Col("Growth", _float_en(-5, 15), "float"),
            Col("Country", _choice("Poland", "Germany", "France"), "string"),
        ],
    ),
    FileSpec(
        "big-numbers",
        "compact YYYYMMDD dates next to integers in the millions",
        [
            Col("Day", _date("YYYYMMDD"), "date"),
            Col("Population", _int(3_000_000, 40_000_000), "integer"),
            Col("Visits", _int(100, 900), "integer"),
        ],
    ),
    FileSpec(
        "quoted",
        "quoted cells containing the delimiter",
        [
            Col("Company", _choice("Acme, Inc.", "Globex, LLC", "Initech"), "string"),
            Col("Employees", _int(5, 5000), "integer"),
            Col("Revenue", _float_en(1000, 900000, thousands=True), "float"),
        ],
    ),
]


# ----------------------------------------------------------------------
# Measurement
# ----------------------------------------------------------------------

_ORDER_BY_LOCALE = {"en_US": "mdy", "en_GB": "dmy", "de_DE": "dmy"}


@dataclass
class ColumnResult:
    file: str
    column: str
    expected: str
    proposed: str
    outcome: str
    detail: str = ""


@dataclass
class FileResult:
    spec: FileSpec
    delimiter_ok: bool
    header_ok: bool
    needs_review: bool
    columns: list[ColumnResult]


def _outcome(col: Col, proposed: ColumnProposal, right: bool, flagged: bool) -> str:
    if col.review:
        return "flagged" if proposed.ambiguous else "silent_error"
    if flagged:
        return "flagged"
    if right:
        return "correct"
    return "kept_as_text" if proposed.type == "string" else "silent_error"


def _judge(spec: FileSpec, col: Col, proposed: ColumnProposal, header_unsure: bool) -> ColumnResult:
    order = _ORDER_BY_LOCALE.get(proposed.locale)
    right = proposed.type == col.type and (col.order is None or order == col.order)
    flagged = proposed.ambiguous or header_unsure
    detail = proposed.type
    if proposed.type == "date" and col.order:
        detail += f", {order or proposed.locale}"
    expected = col.type + (f", {col.order}" if col.order else "")
    outcome = _outcome(col, proposed, right, flagged)
    return ColumnResult(spec.name, col.name, expected, proposed.type, outcome, detail)


def run_file(spec: FileSpec) -> FileResult:
    table = read_delimited(spec.render())
    proposal = build_proposal(table.rows, delimiter=table.delimiter, encoding=table.encoding)
    by_name = {c.source_name: c for c in proposal.columns}
    results = []
    for col in spec.columns:
        proposed = by_name.get(col.name)
        if proposed is None:
            results.append(ColumnResult(spec.name, col.name, col.type, "missing", "silent_error"))
            continue
        results.append(_judge(spec, col, proposed, proposal.confidence < 0.7))
    return FileResult(
        spec,
        delimiter_ok=table.delimiter == spec.delimiter,
        header_ok=proposal.header_row == spec.header_row,
        needs_review=proposal.needs_review,
        columns=results,
    )


def run() -> list[FileResult]:
    return [run_file(s) for s in CORPUS]


def summary(results: list[FileResult]) -> dict[str, int]:
    outcomes = Counter(c.outcome for r in results for c in r.columns)
    return {
        "files": len(results),
        "columns": sum(len(r.columns) for r in results),
        "delimiter_ok": sum(r.delimiter_ok for r in results),
        "header_ok": sum(r.header_ok for r in results),
        "correct": outcomes["correct"],
        "flagged": outcomes["flagged"],
        "kept_as_text": outcomes["kept_as_text"],
        "silent_error": outcomes["silent_error"],
    }


# ----------------------------------------------------------------------
# Report
# ----------------------------------------------------------------------


def render(results: list[FileResult] | None = None) -> str:
    results = results if results is not None else run()
    s = summary(results)
    names = {"\t": "tab", ",": "comma", ";": "semicolon", "|": "pipe"}
    lines = [
        "# Import detection benchmark",
        "",
        "Generated by `python -m tools.import_benchmark`. Regenerate it after any change to detection;",
        "`tests/unit/test_import_benchmark.py` fails when a number here goes out of date.",
        "",
        "**What this is.** A labelled corpus of messy delimited files (title rows, decimal commas, day-first dates,",
        "codes with leading zeros, null markers, mixed columns, legacy encodings), each generated from a fixed seed.",
        "Every file goes through the same detection the import screen uses, and every column is sorted into one outcome:",
        "",
        "- **correct**: the right type (and day/month order for dates), with no flag;",
        "- **flagged**: shown with a warning on the review screen, so the person publishing sees it. Prism does not",
        "  pick for them, and it does not block publishing either: the person can keep the proposal as it is;",
        "- **kept as text**: a number or date proposed as text, so nothing is altered but the column is less useful;",
        "- **silent error**: a wrong type or date order with no flag. This is the outcome Prism promises to avoid.",
        "",
        "**What it is not.** A measurement on customer files. The files are synthetic, built to look like real exports.",
        "",
        f"**{s['columns']} columns in {s['files']} files: {s['correct']} correct, {s['flagged']} flagged for review, "
        f"{s['kept_as_text']} kept as text, {s['silent_error']} silent errors.** "
        f"Delimiter detected in {s['delimiter_ok']} of {s['files']} files, header row in {s['header_ok']} of {s['files']}.",
        "",
        "| file | what it tests | delimiter | header | columns |",
        "|---|---|---|---|---|",
    ]
    label = {
        "correct": "correct",
        "flagged": "flagged",
        "kept_as_text": "kept as text",
        "silent_error": "**silent error**",
    }
    for r in results:
        cols = "; ".join(
            f"{c.column}: {label[c.outcome]}"
            + ("" if c.outcome == "correct" else f" ({c.detail}, expected {c.expected})")
            for c in r.columns
        )
        lines.append(
            f"| {r.spec.name} | {r.spec.description} | {names[r.spec.delimiter]}"
            f"{'' if r.delimiter_ok else ' (**missed**)'} | {'ok' if r.header_ok else '**wrong**'} | {cols} |"
        )
    lines += [""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    text = render()
    if parser.parse_args().check:
        return 0 if OUT.exists() and OUT.read_text() == text else 1
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
