"""Data checks: rules a dataset's rows must meet, run on every new version.

A check names a column (or the whole dataset) and a rule:

    not_empty   the column has a value in every row (text: not blank either)
    unique      no value appears in more than one row (empty values ignored)
    between     every value lies within ``min`` and/or ``max`` (numbers or dates, inclusive)
    one_of      every value is one of ``values`` (compared as text; empty values ignored)
    min_rows    the dataset has at least ``min`` rows (no column)

``severity`` is "warn" (the failure is recorded and shown) or "block" (a new version that
fails it is refused, so a bad refresh never becomes the data charts show).

Rules run with DuckDB over the version's Arrow table or Parquet file. Column names are quoted
and every value is bound as a parameter, so a rule cannot inject SQL.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.dataset as pads

KINDS = ("not_empty", "unique", "between", "one_of", "min_rows")
SEVERITIES = ("warn", "block")
MAX_CHECKS = 50
MAX_VALUES = 200
SAMPLE = 5
NUMERIC = {"integer", "float"}


class CheckError(ValueError):
    """A rule that cannot be checked against these columns."""


@dataclass(frozen=True)
class Result:
    check: str  # the rule in words
    severity: str
    passed: bool
    failing: int  # rows that break it (for min_rows: rows missing)
    sample: tuple[str, ...] = ()
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "check": self.check,
            "severity": self.severity,
            "passed": self.passed,
            "failing": self.failing,
            "sample": list(self.sample),
        }
        if self.note:
            out["note"] = self.note
        return out


_WHOLE = re.compile(r"^\s*[-+]?\d+\s*$")


def _bound(value: Any, kind: str, column: str) -> int | float | str | None:
    """A between-check bound: a number for number columns (whole numbers kept exact), an ISO
    date for date columns."""
    if value is None or value == "":
        return None
    if kind in NUMERIC:
        if isinstance(value, bool):
            raise CheckError(f"{column}: a bound must be a number")
        if isinstance(value, int) or (isinstance(value, str) and _WHOLE.match(value)):
            return int(value)
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise CheckError(f"{column}: '{value}' is not a number") from exc
        if not math.isfinite(number):
            raise CheckError(f"{column}: '{value}' is not a finite number")
        return number
    try:
        return date.fromisoformat(str(value).strip()[:10]).isoformat()
    except ValueError as exc:
        raise CheckError(f"{column}: '{value}' is not a date (YYYY-MM-DD)") from exc


def clean_checks(raw: list[dict[str, Any]], column_types: dict[str, str]) -> list[dict[str, Any]]:
    """Validate rules against a version's columns and return them in stored form."""
    if len(raw) > MAX_CHECKS:
        raise CheckError(f"A dataset holds at most {MAX_CHECKS} checks")
    out: list[dict[str, Any]] = []
    for item in raw:
        kind = str(item.get("kind", ""))
        severity = str(item.get("severity") or "warn")
        if kind not in KINDS:
            raise CheckError(f"Unknown check '{kind}'")
        if severity not in SEVERITIES:
            raise CheckError(f"Unknown severity '{severity}' (warn or block)")
        if kind == "min_rows":
            raw_min = item.get("min")
            whole = (
                (isinstance(raw_min, int) and not isinstance(raw_min, bool))
                or (isinstance(raw_min, float) and raw_min.is_integer())
                or (isinstance(raw_min, str) and _WHOLE.match(raw_min))
            )
            if not whole:
                raise CheckError("A row-count check needs a whole number")
            n = int(raw_min)  # type: ignore[arg-type]
            if n < 1:
                raise CheckError("A row-count check needs at least 1 row")
            out.append({"kind": kind, "min": n, "severity": severity})
            continue
        column = str(item.get("column") or "")
        ctype = column_types.get(column)
        if ctype is None:
            raise CheckError(f"No column named '{column}'")
        entry: dict[str, Any] = {"kind": kind, "column": column, "severity": severity}
        if kind == "between":
            if ctype not in NUMERIC and ctype != "date":
                raise CheckError(f"{column} holds {ctype}; a range needs numbers or dates")
            lo, hi = _bound(item.get("min"), ctype, column), _bound(item.get("max"), ctype, column)
            if lo is None and hi is None:
                raise CheckError(f"{column}: give a minimum, a maximum or both")
            if lo is not None and hi is not None and lo > hi:  # type: ignore[operator]
                raise CheckError(f"{column}: the minimum is above the maximum")
            entry.update(min=lo, max=hi)
        elif kind == "one_of":
            if ctype == "float":
                raise CheckError(f"{column} holds decimals; use a range instead of a list")
            values = [str(v).strip() for v in item.get("values") or [] if str(v).strip()]
            values = list(dict.fromkeys(values))
            if not values:
                raise CheckError(f"{column}: list the allowed values")
            if len(values) > MAX_VALUES:
                raise CheckError(f"{column}: at most {MAX_VALUES} allowed values")
            entry["values"] = values
        out.append(entry)
    return out


def describe(check: dict[str, Any]) -> str:
    """A rule in words, as the dataset page and error messages show it."""
    kind, col = check["kind"], check.get("column", "")
    if kind == "min_rows":
        return f"At least {check['min']:,} rows"
    if kind == "not_empty":
        return f"{col} is never empty"
    if kind == "unique":
        return f"{col} is unique"
    if kind == "between":
        lo, hi = check.get("min"), check.get("max")

        def show(v: Any) -> str:
            return f"{v:g}" if isinstance(v, float) else str(v)

        if lo is not None and hi is not None:
            return f"{col} is between {show(lo)} and {show(hi)}"
        return f"{col} is at least {show(lo)}" if lo is not None else f"{col} is at most {show(hi)}"
    values = check.get("values", [])
    shown = ", ".join(values[:5]) + (f" (+{len(values) - 5})" if len(values) > 5 else "")
    return f"{col} is one of {shown}"


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _one(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any]) -> int:
    row = con.execute(sql, params).fetchone()
    return int(row[0] or 0) if row else 0


def _show(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _sample(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any]) -> tuple[str, ...]:
    return tuple(_show(r[0]) for r in con.execute(sql, params).fetchall())


def run_checks(
    source: pa.Table | str | Path, checks: list[dict[str, Any]], column_types: dict[str, str]
) -> list[Result]:
    """Run stored rules against a version (an Arrow table, or the path of its Parquet file)."""
    if not checks:
        return []
    con = duckdb.connect(database=":memory:")
    try:
        data = (
            source if isinstance(source, pa.Table) else pads.dataset(str(source), format="parquet")
        )
        con.register("t", data)
        rows = _one(con, "SELECT count(*) FROM t", [])
        return [_guarded(con, c, column_types, rows) for c in checks]
    finally:
        con.close()


def _guarded(
    con: duckdb.DuckDBPyConnection, check: dict[str, Any], types: dict[str, str], rows: int
) -> Result:
    """A rule that cannot run on this version fails at its own severity rather than aborting."""
    try:
        return _run(con, check, types, rows)
    except duckdb.Error:
        return Result(
            describe(check),
            check.get("severity", "warn"),
            False,
            rows,
            note="The rule no longer fits this column; edit it",
        )


def _run(
    con: duckdb.DuckDBPyConnection, check: dict[str, Any], types: dict[str, str], rows: int
) -> Result:
    kind, severity, text = check["kind"], check.get("severity", "warn"), describe(check)
    if kind == "min_rows":
        missing = max(0, int(check["min"]) - rows)
        return Result(text, severity, missing == 0, missing, note=f"{rows:,} rows")
    col = check["column"]
    ctype = types.get(col)
    if ctype is None:
        return Result(text, severity, False, rows, note=f"This version has no column {col}")
    c = _q(col)
    if kind == "not_empty":
        blank = f" OR trim({c}) = ''" if ctype == "string" else ""
        failing = _one(con, f"SELECT count(*) FROM t WHERE {c} IS NULL{blank}", [])
        return Result(text, severity, failing == 0, failing)
    if kind == "unique":
        dupes = (
            f"SELECT {c} AS v, count(*) AS n FROM t WHERE {c} IS NOT NULL GROUP BY 1 HAVING n > 1"
        )
        failing = _one(con, f"SELECT coalesce(sum(n), 0) FROM ({dupes})", [])
        sample = _sample(con, f"SELECT v FROM ({dupes}) ORDER BY n DESC, v LIMIT {SAMPLE}", [])
        return Result(text, severity, failing == 0, failing, sample)
    if kind == "between":
        bounds = [b for b in (check.get("min"), check.get("max")) if b is not None]
        numeric = all(isinstance(b, (int, float)) and not isinstance(b, bool) for b in bounds)
        if (ctype in NUMERIC) != numeric or (ctype not in NUMERIC and ctype != "date"):
            return Result(
                text, severity, False, rows, note=f"{col} now holds {ctype}; edit the range"
            )

        def cast(b: Any) -> str:
            if ctype not in NUMERIC:
                return "DATE"
            return "HUGEINT" if isinstance(b, int) else "DOUBLE"  # whole numbers stay exact

        conds, params = [], []
        if check.get("min") is not None:
            conds.append(f"{c} < CAST(? AS {cast(check['min'])})")
            params.append(check["min"])
        if check.get("max") is not None:
            conds.append(f"{c} > CAST(? AS {cast(check['max'])})")
            params.append(check["max"])
        where = f"{c} IS NOT NULL AND ({' OR '.join(conds)})"
        failing = _one(con, f"SELECT count(*) FROM t WHERE {where}", params)
        sample = _sample(
            con, f"SELECT DISTINCT {c} FROM t WHERE {where} ORDER BY 1 LIMIT {SAMPLE}", params
        )
        return Result(text, severity, failing == 0, failing, sample)
    # one_of
    where = f"{c} IS NOT NULL AND NOT list_contains(CAST(? AS VARCHAR[]), CAST({c} AS VARCHAR))"
    params = [list(check.get("values", []))]
    failing = _one(con, f"SELECT count(*) FROM t WHERE {where}", params)
    sample = _sample(
        con,
        f"SELECT CAST({c} AS VARCHAR) FROM t WHERE {where} GROUP BY 1 ORDER BY count(*) DESC, 1 "
        f"LIMIT {SAMPLE}",
        params,
    )
    return Result(text, severity, failing == 0, failing, sample)


def blocking(results: list[Result]) -> list[Result]:
    """The failed checks that refuse a new version."""
    return [r for r in results if not r.passed and r.severity == "block"]
