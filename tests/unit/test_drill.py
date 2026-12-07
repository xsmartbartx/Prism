"""Drill-down: a click takes a chart one level down its drill path."""

from __future__ import annotations

from datetime import date

from data.query import QuerySpec
from data.query.spec import AggFunction, AggregationSpec, SortDir, SortSpec, TimeGrain
from presentation.spec.view_spec import Encoding, EncodingChannel, MarkType, ViewSpec, validate_view
from server.services.drill import apply_drill, drill_errors, drill_levels, parse_drill

REV = [AggregationSpec(column="Revenue", function=AggFunction.SUM)]
Q = QuerySpec(dimensions=["Region"], measures=REV, sort=[SortSpec(column="Region", direction=SortDir.ASC)])
V = ViewSpec(mark=MarkType.BAR, encodings=[Encoding(channel=EncodingChannel.X, field="Region", label="Area"),
                                           Encoding(channel=EncodingChannel.Y, field="Revenue")],
             drill=[{"field": "Product"}, {"field": "Order Date", "time_grain": "month"}])


def view(**changes: object) -> ViewSpec:
    """V with changes, validated (model_copy would leave nested dicts unparsed)."""
    return ViewSpec.model_validate({**V.model_dump(), **changes})


def test_levels_and_params() -> None:
    assert drill_levels(Q, V) == [("Region", None), ("Product", None), ("Order Date", "month")]
    assert drill_levels(Q, view(drill=[])) == []
    params = [("dr", "c1:EU"), ("dr", "c2:US"), ("dr", "c1:Widget"), ("fv0", "x"), ("dr", "c1:")]
    assert parse_drill(params, "c1") == ["EU", "Widget"]


def test_one_and_two_levels_down() -> None:
    q, v, steps, taken = apply_drill(Q, V, ["EU"])
    assert taken == ["EU"] and q.dimensions == ["Product"] and q.sort[0].column == "Product"
    assert v.encoding_for(EncodingChannel.X).field == "Product"
    assert v.encoding_for(EncodingChannel.X).label is None  # the axis title was the old field's
    assert [(s.field, s.values) for s in steps] == [("Region", ("EU",))]
    q, v, steps, taken = apply_drill(Q, V, ["EU", "Widget", "ignored: no level below"])
    assert taken == ["EU", "Widget"] and q.dimensions == ["Order Date"]
    assert q.time_grain == {"Order Date": TimeGrain.MONTH} and v.time_grain == "month"


def test_time_levels_filter_the_whole_bucket() -> None:
    q0 = QuerySpec(dimensions=["Order Date"], measures=REV, time_grain={"Order Date": TimeGrain.YEAR})
    v0 = view(encodings=[{"channel": "x", "field": "Order Date"}, {"channel": "y", "field": "Revenue"}],
              drill=[{"field": "Order Date", "time_grain": "month"}])
    q, v, steps, taken = apply_drill(q0, v0, ["2025-01-01"])
    assert v.time_grain == "month" and taken == ["2025-01-01"]
    assert q.dimensions == ["Order Date"] and q.time_grain == {"Order Date": TimeGrain.MONTH}
    assert (steps[0].start, steps[0].end) == (date(2025, 1, 1), date(2025, 12, 31))
    # A value that is not a date stops the drill where it is.
    assert apply_drill(q0, v0, ["soon"])[3] == []


def test_checks() -> None:
    assert validate_view(V, []) == []
    pie = view(mark="pie")
    assert any("for bar, line and area" in e for e in validate_view(pie, []))
    twice = view(drill=[{"field": "Product"}, {"field": "Product"}])
    assert any("each level once" in e for e in validate_view(twice, []))
    types = {"Region": "string", "Product": "string", "Order Date": "date"}
    assert drill_errors(V, types) == []
    bad = view(drill=[{"field": "Nope"}, {"field": "Product", "time_grain": "month"}])
    assert [e.split(",")[0] for e in drill_errors(bad, types)] == [
        "The drill path uses 'Nope'", "'Product' is not a date"]
