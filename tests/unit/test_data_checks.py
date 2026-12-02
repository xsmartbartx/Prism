"""Data checks: rules validated against columns, run with bound values, failures counted."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from data.quality.checks import CheckError, blocking, clean_checks, describe, run_checks

TYPES = {"Region": "string", "Revenue": "float", "Order ID": "integer", "Day": "date", 'Odd "name"': "boolean"}
TABLE = pa.table({
    "Region": ["EU", "US", None, " ", "Asia", "EU"],
    "Revenue": [10.0, -5.0, 3.0, None, 2000.0, 7.0],
    "Order ID": [1, 2, 2, 3, 4, 4],
    "Day": [date(2026, 1, 1), date(2026, 2, 1), date(2025, 12, 1), None, date(2026, 3, 1), date(2026, 1, 5)],
    'Odd "name"': [True, False, True, True, None, False],
})


def run(*raw: dict[str, object]) -> list[dict[str, object]]:
    return [r.to_dict() for r in run_checks(TABLE, clean_checks(list(raw), TYPES), TYPES)]


def test_each_rule() -> None:
    (empty,) = run({"kind": "not_empty", "column": "Region"})
    assert (empty["passed"], empty["failing"]) == (False, 2)  # a missing value and a blank one
    (unique,) = run({"kind": "unique", "column": "Order ID", "severity": "block"})
    assert (unique["failing"], unique["sample"], unique["severity"]) == (4, ["2", "4"], "block")
    (rng,) = run({"kind": "between", "column": "Revenue", "min": 0, "max": "1000"})
    assert (rng["failing"], rng["sample"], rng["check"]) == (2, ["-5", "2000"], "Revenue is between 0 and 1000")
    (dates,) = run({"kind": "between", "column": "Day", "min": "2026-01-01"})
    assert (dates["failing"], dates["sample"], dates["check"]) == (1, ["2025-12-01"], "Day is at least 2026-01-01")
    (allowed,) = run({"kind": "one_of", "column": "Region", "values": ["EU", "US", " EU "]})
    assert (allowed["failing"], allowed["sample"]) == (2, [" ", "Asia"])  # empty values are not judged
    (rows,) = run({"kind": "min_rows", "min": 10})
    assert (rows["passed"], rows["failing"], rows["note"]) == (False, 4, "6 rows")
    (odd,) = run({"kind": "one_of", "column": 'Odd "name"', "values": ["true"]})
    assert (odd["failing"], odd["sample"]) == (2, ["false"])
    assert all(r["passed"] for r in run({"kind": "min_rows", "min": 6}, {"kind": "not_empty", "column": "Order ID"}))


def test_values_are_data_not_sql() -> None:
    (r,) = run({"kind": "one_of", "column": "Region", "values": ["EU') OR 1=1 --", "US"]})
    assert r["failing"] == 4  # EU, EU, blank and Asia all fail: the quote did nothing


def test_a_missing_column_fails_rather_than_passing() -> None:
    rules = clean_checks([{"kind": "not_empty", "column": "Region", "severity": "block"}], TYPES)
    (r,) = run_checks(TABLE.drop(["Region"]), rules, {k: v for k, v in TYPES.items() if k != "Region"})
    assert not r.passed and r.note == "This version has no column Region" and blocking([r]) == [r]


def test_runs_on_a_stored_version(tmp_path: Path) -> None:
    path = tmp_path / "v1.parquet"
    pq.write_table(TABLE, path)
    (r,) = run_checks(path, clean_checks([{"kind": "unique", "column": "Order ID"}], TYPES), TYPES)
    assert r.failing == 4


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"kind": "nope", "column": "Region"}, "Unknown check"),
        ({"kind": "not_empty", "column": "Nope"}, "No column named 'Nope'"),
        ({"kind": "not_empty", "column": "Region", "severity": "fatal"}, "Unknown severity"),
        ({"kind": "between", "column": "Region", "min": 1}, "a range needs numbers or dates"),
        ({"kind": "between", "column": "Revenue"}, "give a minimum, a maximum or both"),
        ({"kind": "between", "column": "Revenue", "min": 5, "max": 1}, "minimum is above the maximum"),
        ({"kind": "between", "column": "Revenue", "min": "lots"}, "is not a number"),
        ({"kind": "between", "column": "Day", "max": "soon"}, "is not a date"),
        ({"kind": "one_of", "column": "Region", "values": [" ", ""]}, "list the allowed values"),
        ({"kind": "min_rows", "min": 0}, "at least 1 row"),
        ({"kind": "min_rows", "min": "many"}, "whole number"),
    ],
)
def test_rules_are_checked(raw: dict[str, object], message: str) -> None:
    with pytest.raises(CheckError, match=message):
        clean_checks([raw], TYPES)


def test_stored_form_and_words() -> None:
    rules = clean_checks([
        {"kind": "between", "column": "Revenue", "max": "1e6", "severity": "block"},
        {"kind": "one_of", "column": "Region", "values": ["EU", "US", "EU", "APAC", "LATAM", "MEA", "NA"]},
        {"kind": "min_rows", "min": "1500", "column": "ignored"},
    ], TYPES)
    assert rules[0] == {"kind": "between", "column": "Revenue", "severity": "block", "min": None, "max": 1000000.0}
    assert rules[1]["values"] == ["EU", "US", "APAC", "LATAM", "MEA", "NA"]  # duplicates dropped
    assert rules[2] == {"kind": "min_rows", "min": 1500, "severity": "warn"}
    assert [describe(r) for r in rules] == [
        "Revenue is at most 1e+06",
        "Region is one of EU, US, APAC, LATAM, MEA (+1)",
        "At least 1,500 rows",
    ]
    with pytest.raises(CheckError, match="at most 50"):
        clean_checks([{"kind": "min_rows", "min": 1}] * 51, TYPES)


def test_whole_number_bounds_stay_exact() -> None:
    big = 9007199254740993  # not representable as a float
    types = {"n": "integer"}
    rules = clean_checks([{"kind": "between", "column": "n", "max": str(big - 1)}], types)
    assert rules[0]["max"] == big - 1 and isinstance(rules[0]["max"], int)
    (r,) = run_checks(pa.table({"n": pa.array([big - 1, big], pa.int64())}), rules, types)
    assert (r.failing, r.sample) == (1, (str(big),))  # a DOUBLE comparison would pass both
    assert clean_checks([{"kind": "between", "column": "n", "min": "0.5"}], types)[0]["min"] == 0.5


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"kind": "min_rows", "min": 1.9}, "whole number"),
        ({"kind": "min_rows", "min": "1.5"}, "whole number"),
        ({"kind": "min_rows", "min": True}, "whole number"),
        ({"kind": "between", "column": "Revenue", "max": "inf"}, "finite"),
        ({"kind": "one_of", "column": "Revenue", "values": ["1.5"]}, "holds decimals"),
    ],
)
def test_more_rules_are_checked(raw: dict[str, object], message: str) -> None:
    with pytest.raises(CheckError, match=message):
        clean_checks([raw], TYPES)
    assert clean_checks([{"kind": "min_rows", "min": 12.0}], TYPES)[0]["min"] == 12


def test_a_rule_that_no_longer_fits_fails_at_its_own_severity() -> None:
    dated = clean_checks([{"kind": "between", "column": "Day", "min": "2026-01-01"}], TYPES)
    # The column now holds numbers: the date bound cannot apply, and the load is not aborted.
    (r,) = run_checks(pa.table({"Day": [1.0, 2.0]}), dated, {"Day": "float"})
    assert (r.passed, r.severity, r.note) == (False, "warn", "Day now holds float; edit the range")
    assert blocking([r]) == []
    # Data that DuckDB cannot compare at all is a failure of that rule, not an exception.
    ranged = clean_checks([{"kind": "between", "column": "Order ID", "min": 1, "severity": "block"}], TYPES)
    (r,) = run_checks(pa.table({"Order ID": ["x", "y"]}), ranged, TYPES)
    assert not r.passed and r.note == "The rule no longer fits this column; edit it" and blocking([r]) == [r]
