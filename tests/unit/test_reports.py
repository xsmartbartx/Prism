"""Emailed reports: when they run, what is accepted, and what the message says."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from presentation.spec.view_spec import ViewSpec
from server.errors import BadRequest
from server.services.dashboard_content import ChartPart, DashboardContent, TextPart
from server.services.dashboard_filters import Selection
from server.services.reports import When, clean, compose, describe, next_run


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


@pytest.mark.parametrize(
    ("when", "after", "expected"),
    [
        (When("daily", 8, "UTC"), utc(2026, 12, 10, 7, 59), utc(2026, 12, 10, 8)),
        (When("daily", 8, "UTC"), utc(2026, 12, 10, 8), utc(2026, 12, 11, 8)),  # not twice
        # 08:00 in Warsaw is 07:00 UTC in winter and 06:00 UTC in summer.
        (When("daily", 8, "Europe/Warsaw"), utc(2026, 12, 10, 12), utc(2026, 12, 11, 7)),
        (When("daily", 8, "Europe/Warsaw"), utc(2026, 7, 1, 12), utc(2026, 7, 2, 6)),
        # Thursday 10 December; Monday is weekday 0.
        (When("weekly", 9, "UTC", weekday=0), utc(2026, 12, 10, 12), utc(2026, 12, 14, 9)),
        (When("weekly", 9, "UTC", weekday=3), utc(2026, 12, 10, 8), utc(2026, 12, 10, 9)),
        (When("monthly", 6, "UTC", day=1), utc(2026, 12, 10), utc(2027, 1, 1, 6)),
        (When("monthly", 6, "UTC", day=28), utc(2027, 2, 1), utc(2027, 2, 28, 6)),
        # New York is behind UTC: 23:00 there on the 9th is 04:00 UTC on the 10th.
        (When("daily", 23, "America/New_York"), utc(2026, 12, 10, 3), utc(2026, 12, 10, 4)),
        # A skipped hour (clocks go forward at 02:00 on 29 March) runs an hour later.
        (When("daily", 2, "Europe/Warsaw"), utc(2026, 3, 28, 12), utc(2026, 3, 29, 1)),
    ],
)
def test_next_run(when: When, after: datetime, expected: datetime) -> None:
    assert next_run(when, after) == expected


def test_describe() -> None:
    assert describe(When("weekly", 8, "Europe/Warsaw", weekday=0)) == (
        "every Monday at 08:00 (Europe/Warsaw)"
    )
    assert describe(When("monthly", 6, "UTC", day=1)) == "on day 1 of every month at 06:00 (UTC)"
    assert describe(When("daily", 17, "UTC")) == "every day at 17:00 (UTC)"


GOOD = {"subject": "Weekly sales", "recipients": ["ada@acme.test", " Bo@Example.com "],
        "frequency": "weekly", "weekday": 0, "hour": 8, "timezone": "Europe/Warsaw",
        "params": [["fv0", "EU"], ["fr1", "last_month"], ["xf", "Region"], ["dr", "c:EU"]]}


def test_clean_keeps_what_is_valid() -> None:
    out = clean({**GOOD, "recipients": [*GOOD["recipients"], "ADA@acme.test", ""]})
    assert out["recipients"] == ["ada@acme.test", "Bo@Example.com"]  # trimmed, no duplicates
    assert out["params"] == [["fv0", "EU"], ["fr1", "last_month"]]  # filters only
    assert out["weekday"] == 0 and out["day"] is None and out["attach_workbook"] is True


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"subject": "  "}, "subject"),
        ({"subject": "Hi\nBcc: x@evil.test"}, "one line"),
        ({"recipients": []}, "at least one"),
        ({"recipients": ["Ada <ada@acme.test>"]}, "is not an email address"),
        ({"recipients": ["a@b.test,c@d.test"]}, "is not an email address"),
        ({"recipients": [f"p{i}@acme.test" for i in range(21)]}, "at most 20"),
        ({"frequency": "hourly"}, "daily, weekly or monthly"),
        ({"weekday": None}, "day of the week"),
        ({"frequency": "monthly", "day": 31}, "1 to 28"),
        ({"hour": 24}, "0 to 23"),
        ({"timezone": "Mars/Olympus"}, "not a time zone"),
        ({"params": [["fv0"]]}, "pairs"),
    ],
)
def test_clean_says_what_to_fix(change: dict[str, object], words: str) -> None:
    with pytest.raises(BadRequest, match=words):
        clean({**GOOD, **change})


def view(**kw: object) -> ViewSpec:
    return ViewSpec.model_validate(kw)


BAR = view(mark="bar", number_format="currency", currency="EUR",
           encodings=[{"channel": "x", "field": "Region"},
                      {"channel": "y", "field": "Revenue", "label": "Sales"}])
TREND = view(mark="kpi", time_grain="month", compare="previous",
             encodings=[{"channel": "x", "field": "Order Date"}, {"channel": "y", "field": "Revenue"}])


def content() -> DashboardContent:
    rows = [{"Region": f"R{i:02d}", "Revenue": 1000.0 * i} for i in range(1, 13)]
    return DashboardContent(
        dashboard_id="d1",
        name="Sales <Q4>",
        description="",
        parts=[
            ChartPart("k", "Revenue trend", ["Order Date", "Revenue"],
                      [{"Order Date": date(2026, 10, 1), "Revenue": 100.0},
                       {"Order Date": date(2026, 11, 1), "Revenue": 125.0}], TREND),
            TextPart("**Note:** prices rose in *November*"),
            ChartPart("b", "By <b>region</b>", ["Region", "Revenue"], rows, BAR,
                      notes=["Not filtered by Ordered"]),
        ],
        selections=[Selection(0, "Region", "values", "Region", values=("EU", "US"))],
    )


def test_the_message() -> None:
    at = datetime(2026, 12, 14, 8, tzinfo=ZoneInfo("Europe/Warsaw"))
    r = compose(content(), subject="Weekly sales", link="https://prism.test/dashboards/d1?fv0=EU",
                when_text="every Monday at 08:00 (Europe/Warsaw)", owner="ada@acme.test", at=at,
                attach=b"xlsx")
    assert r.subject == "Weekly sales"
    assert r.attachment == ("Sales Q4 2026-12-14.xlsx", b"xlsx",
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    # The KPI's figure and change, as on the dashboard.
    assert "Revenue · Nov 2026: 125 · ▲ 25% vs Oct 2026 (100)" in r.text
    assert "color:#15803d" in r.html  # a rise, and higher is better
    # The chart's first rows, formatted as the chart formats them, then where the rest are.
    assert "Region | Sales" in r.text and "R01 | €1,000.00" in r.text and "R11" not in r.text
    assert "First 10 of 12 rows; all of them are in the attached workbook." in r.text
    assert "Filters: Region: EU, US" in r.text and "Note: Not filtered by Ordered" in r.text
    assert "As of 14 December 2026, 08:00 CET" in r.text
    assert "for ada@acme.test, who scheduled this report every Monday at 08:00" in r.text
    # Everything from the data or the dashboard is escaped; the note is built, not passed through.
    assert "Sales &lt;Q4&gt;" in r.html and "By &lt;b&gt;region&lt;/b&gt;" in r.html
    assert "<b>region" not in r.html and "<strong>Note:</strong>" in r.html
    assert 'href="https://prism.test/dashboards/d1?fv0=EU"' in r.html

    plain = compose(content(), subject="S", link="https://prism.test/d", when_text="daily",
                    owner="ada@acme.test", at=at, attach=None)
    assert plain.attachment is None and "open the dashboard for all of them." in plain.text
