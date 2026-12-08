"""Drill-down: a click takes a chart one level down its drill path."""

from __future__ import annotations

from datetime import date

from data.query import QuerySpec
from data.query.spec import AggFunction, AggregationSpec, SortDir, SortSpec, TimeGrain
from presentation.spec.view_spec import EncodingChannel, MarkType, ViewSpec, validate_view
from server.services.drill import apply_drill, drill_errors, drill_levels, parse_drill

REV = [AggregationSpec(column="Revenue", function=AggFunction.SUM)]
TYPES = {"Region": "string", "Product": "string", "Order Date": "date", "Price": "float",
         "Units": "integer", "Revenue": "float"}
Q = QuerySpec(dimensions=["Region"], measures=REV, sort=[SortSpec(column="Region", direction=SortDir.ASC)])
V = ViewSpec.model_validate({
    "mark": "bar",
    "encodings": [{"channel": "x", "field": "Region", "label": "Area"}, {"channel": "y", "field": "Revenue"}],
    "drill": [{"field": "Product"}, {"field": "Order Date", "time_grain": "month"}],
})


def view(**changes: object) -> ViewSpec:
    """V with changes, validated (model_copy would leave nested dicts unparsed)."""
    return ViewSpec.model_validate({**V.model_dump(), **changes})


def filters(q: QuerySpec) -> list[tuple[str, str, object]]:
    return [(f.column, f.operator.value, f.value) for f in q.filters]


def test_levels_and_params() -> None:
    assert drill_levels(Q, V) == [("Region", None), ("Product", None), ("Order Date", "month")]
    assert drill_levels(Q, view(drill=[])) == []
    params = [("dr", "c1:EU"), ("dr", "c2:US"), ("dr", "c1:Widget"), ("fv0", "x")]
    assert parse_drill(params, "c1") == ["EU", "Widget"]
    # A bad step ends the path there: later values must not shift onto earlier levels.
    assert parse_drill([("dr", "c1:"), ("dr", "c1:Widget")], "c1") == []
    assert parse_drill([("dr", "c1:EU"), ("dr", "c1:"), ("dr", "c1:Widget")], "c1") == ["EU"]


def test_one_and_two_levels_down() -> None:
    q, v, taken = apply_drill(Q, V, ["EU"], TYPES)
    assert taken == ["EU"] and q.dimensions == ["Product"] and q.sort[0].column == "Product"
    assert filters(q) == [("Region", "eq", "EU")]
    x = v.encoding_for(EncodingChannel.X)
    assert x is not None and x.field == "Product" and x.label is None  # the label was the old field's
    q, v, taken = apply_drill(Q, V, ["EU", "Widget", "ignored: no level below"], TYPES)
    assert taken == ["EU", "Widget"] and q.dimensions == ["Order Date"]
    assert q.time_grain == {"Order Date": TimeGrain.MONTH} and v.time_grain == "month"


def test_time_levels_filter_the_whole_bucket() -> None:
    q0 = QuerySpec(dimensions=["Order Date"], measures=REV, time_grain={"Order Date": TimeGrain.YEAR})
    v0 = view(encodings=[{"channel": "x", "field": "Order Date"}, {"channel": "y", "field": "Revenue"}],
              drill=[{"field": "Order Date", "time_grain": "month"}])
    q, v, taken = apply_drill(q0, v0, ["2025-01-01"], TYPES)
    assert taken == ["2025-01-01"] and v.time_grain == "month"
    assert q.dimensions == ["Order Date"] and q.time_grain == {"Order Date": TimeGrain.MONTH}
    assert filters(q) == [("Order Date", "gte", date(2025, 1, 1)), ("Order Date", "lte", date(2025, 12, 31))]
    assert apply_drill(q0, v0, ["soon"], TYPES)[2] == []  # not a date: no drill


def test_number_levels_are_typed_and_bad_values_stop() -> None:
    q0 = QuerySpec(dimensions=["Price"], measures=REV)
    v0 = view(encodings=[{"channel": "x", "field": "Price"}, {"channel": "y", "field": "Revenue"}],
              drill=[{"field": "Region"}])
    q, _, taken = apply_drill(q0, v0, ["3.5"], TYPES)
    assert taken == ["3.5"] and filters(q) == [("Price", "eq", 3.5)]  # a decimal axis filters too
    q1 = QuerySpec(dimensions=["Units"], measures=REV)
    v1 = view(encodings=[{"channel": "x", "field": "Units"}, {"channel": "y", "field": "Revenue"}],
              drill=[{"field": "Region"}])
    assert apply_drill(q1, v1, ["many"], TYPES) == (q1, v1, [])  # unreadable: stays at the top


def test_drilling_into_the_colour_field_groups_it_once() -> None:
    q0 = QuerySpec(dimensions=["Region", "Product"], measures=REV)
    v0 = view(encodings=[{"channel": "x", "field": "Region"}, {"channel": "y", "field": "Revenue"},
                         {"channel": "color", "field": "Product"}], drill=[{"field": "Product"}])
    q, _, _ = apply_drill(q0, v0, ["EU"], TYPES)
    assert q.dimensions == ["Product"]


def test_checks() -> None:
    assert validate_view(V, []) == []
    assert any("for bar, line and area" in e for e in validate_view(view(mark="pie"), []))
    twice = view(drill=[{"field": "Product"}, {"field": "Product"}])
    assert any("each level once" in e for e in validate_view(twice, []))
    assert drill_errors(V, Q, TYPES) == []
    bad = view(drill=[{"field": "Nope"}, {"field": "Product", "time_grain": "month"}, {"field": "Revenue"}])
    assert [e.split(",")[0].split(";")[0] for e in drill_errors(bad, Q, TYPES)] == [
        "The drill path uses 'Nope'", "'Product' is not a date", "'Revenue' is the chart's value"]
    raw = QuerySpec(columns=["Region", "Revenue"])
    assert drill_errors(V, raw, TYPES) == ["Drill-down needs a chart that groups by its x axis"]
    assert validate_view(V.model_copy(update={"mark": MarkType.BAR}), []) == []
