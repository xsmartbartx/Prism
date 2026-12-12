"""Reading a KPI for an alert, deciding a crossing, and the email it sends."""

from __future__ import annotations

from typing import Any

import pytest

from presentation.spec.view_spec import ViewSpec
from server.errors import BadRequest
from server.services import alerts

MONTHLY = [
    {"d": "2026-01-15", "v": 100.0},
    {"d": "2026-02-10", "v": 80.0},
    {"d": "2026-03-03", "v": 90.0},
]


def _view(**extra: Any) -> ViewSpec:
    enc = [{"channel": "y", "field": "v", "label": "Revenue"}]
    if extra.pop("over_time", True):
        enc.insert(0, {"channel": "x", "field": "d"})
    return ViewSpec.model_validate(
        {"mark": "kpi", "time_grain": "month", "encodings": enc, **extra}
    )


def test_reads_the_latest_period_and_its_change() -> None:
    r = alerts.read(_view(compare="previous"), MONTHLY)
    assert (r.label, r.period, r.value, r.value_text) == ("Revenue", "Mar 2026", 90.0, "90")
    assert r.change == pytest.approx(12.5) and r.change_text == "+12.5%" and r.can_change
    assert r.compared_with == "Feb 2026"
    yearly = alerts.read(_view(compare="year"), [*MONTHLY, {"d": "2025-03-09", "v": 60.0}])
    assert yearly.compared_with == "Mar 2025" and yearly.change == pytest.approx(50.0)
    assert alerts.measured(r, "value") == 90.0 and alerts.measured(r, "change") == pytest.approx(
        12.5
    )

    plain = alerts.read(_view(), MONTHLY)
    assert plain.change is None and plain.change_text == "" and not plain.can_change


def test_percentages_are_read_as_shown() -> None:
    rows = [{"d": "2026-02-01", "v": 0.25}, {"d": "2026-03-01", "v": 0.22}]
    r = alerts.read(_view(compare="previous", number_format="percent"), rows)
    assert r.value == pytest.approx(22.0) and r.unit == "%"
    assert r.change == pytest.approx(-3.0) and r.change_text == "-3.0pp" and r.change_unit == " pp"
    u = alerts.units(_view(compare="previous", number_format="percent"))
    assert alerts.describe("value", "below", 20, u) == "Revenue is below 20%"
    assert alerts.describe("change", "below", -2.5, u) == "the change in Revenue is below -2.5 pp"


def test_single_number_kpis_and_missing_values() -> None:
    r = alerts.read(_view(over_time=False), [{"v": 1234.5}])
    assert r.value == 1234.5 and r.period is None and not r.can_change
    assert alerts.read(_view(over_time=False), []).value is None
    assert alerts.read(_view(), []).value_text == "no value"
    no_prev = alerts.read(_view(compare="previous"), [{"d": "2026-03-01", "v": 5}])
    assert no_prev.value == 5 and no_prev.change is None
    zero_prev = alerts.read(
        _view(compare="previous"), [{"d": "2026-02-01", "v": 0}, {"d": "2026-03-01", "v": 5}]
    )
    assert zero_prev.change is None  # no percent change from zero
    with pytest.raises(BadRequest, match="no longer a KPI"):
        alerts.read(
            ViewSpec.model_validate({"mark": "bar", "encodings": [{"channel": "x", "field": "d"}]}),
            [],
        )


def test_crossings_and_threshold_text() -> None:
    assert alerts.crossed(5, "above", 4) and not alerts.crossed(4, "above", 4)
    assert alerts.crossed(3, "below", 4) and not alerts.crossed(4, "below", 4)
    assert [alerts.number_text(x) for x in (50000, 12.5, -10, 0.125, 1e6)] == [
        "50,000",
        "12.5",
        "-10",
        "0.125",
        "1,000,000",
    ]


def test_clean() -> None:
    u = alerts.units(_view(compare="previous"))
    ok = alerts.clean({"operator": "below", "threshold": 10, "recipients": ["a@b.co"]}, u)
    assert ok == {
        "measure": "value",
        "operator": "below",
        "threshold": 10.0,
        "recipients": ["a@b.co"],
        "notify_recovery": True,
        "enabled": True,
    }
    for bad, why in (
        ({"operator": "near"}, "above or below"),
        ({"measure": "trend"}, "value or its change"),
        ({"threshold": True}, "number"),
        ({"threshold": float("nan")}, "number"),
        ({"threshold": 2e15}, "number"),
        ({"recipients": []}, "at least one"),
        ({"recipients": [f"p{i}@b.co" for i in range(21)]}, "An alert can go to at most 20"),
    ):
        with pytest.raises(BadRequest, match=why):
            alerts.clean({"operator": "below", "threshold": 10, "recipients": ["a@b.co"], **bad}, u)
    no_compare = alerts.units(_view())
    change = {"measure": "change", "operator": "below", "threshold": -5, "recipients": ["a@b.co"]}
    with pytest.raises(BadRequest, match="Compare with"):
        alerts.clean(change, no_compare)


def test_compose() -> None:
    r = alerts.read(_view(compare="previous"), MONTHLY)
    msg = alerts.compose(
        "triggered",
        what="Revenue is below 95",
        reading=r,
        chart_name="<b>Rev</b>",
        link="https://p.test/charts/c1?a=1&b=2",
        owner="Ada",
        notify_recovery=True,
    )
    assert msg.subject == "Alert: Revenue is below 95" and msg.attachment is None
    assert msg.text.startswith(
        "Revenue is below 95: Revenue is 90 in Mar 2026 (+12.5% vs Feb 2026)."
    )
    assert (
        "https://p.test/charts/c1?a=1&b=2" in msg.text
        and "another email when it is back" in msg.text
    )
    assert "&lt;b&gt;Rev&lt;/b&gt;" in msg.html and "<b>Rev</b>" not in msg.html
    assert 'href="https://p.test/charts/c1?a=1&amp;b=2"' in msg.html
    back = alerts.compose(
        "recovered",
        what="Revenue is below 95",
        reading=r,
        chart_name="Rev",
        link="https://p.test/c",
        owner="Ada",
        notify_recovery=True,
    )
    assert back.subject == "Back to normal: no longer Revenue is below 95"
    assert "so it is no longer true that Revenue is below 95" in back.text
