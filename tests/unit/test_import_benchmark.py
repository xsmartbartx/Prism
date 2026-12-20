"""Pins the import-detection benchmark (tools/import_benchmark.py).

A failure here means detection changed. If the change is an improvement, regenerate the report
with `python -m tools.import_benchmark` and update the numbers below. The NEXORA product
proof quotes these numbers, so a change here must be reflected there too.
"""

from __future__ import annotations

from tools import import_benchmark as bench


def test_no_column_is_silently_misread():
    results = bench.run()
    silent = [
        (c.file, c.column, c.detail, c.expected)
        for r in results
        for c in r.columns
        if c.outcome == "silent_error"
    ]
    assert silent == []


def test_headline_numbers():
    s = bench.summary(bench.run())
    assert s == {
        "files": 17,
        "columns": 61,
        "delimiter_ok": 17,
        "header_ok": 17,
        "correct": 55,
        "flagged": 6,
        "kept_as_text": 0,
        "silent_error": 0,
    }


def test_every_mixed_column_is_flagged():
    results = {r.spec.name: r for r in bench.run()}
    assert all(c.outcome == "flagged" for c in results["mixed"].columns if c.column != "Item")


def test_the_corpus_is_deterministic():
    first = [s.render() for s in bench.CORPUS]
    second = [s.render() for s in bench.CORPUS]
    assert first == second


def test_the_published_report_is_current():
    assert bench.OUT.exists(), "docs/import-benchmark.md is missing: run python -m tools.import_benchmark"
    assert bench.OUT.read_text() == bench.render(), (
        "docs/import-benchmark.md is out of date: run python -m tools.import_benchmark"
    )
