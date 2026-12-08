"""Drill-down: a chart's category axis stepping down a path of fields or time buckets.

A chart's view lists the levels below its x axis (``view.drill``): other fields (Region →
Product) or the same date at a finer bucket (Order Date by year → by month). On a dashboard,
clicking a mark takes its value one level down: the value becomes a filter on that level's
field, and the chart is grouped by the next level. The path travels in the page address,
one ``dr`` parameter per step, prefixed with the chart's id:

    dr=<chart id>:<value>   (repeatable, in order)

Time levels take the bucket's first day (as the marks' ``data-pick`` carries it) and filter
the whole bucket. Anything malformed is dropped, like other dashboard parameters.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from data.query import QuerySpec
from data.query.compiler import coerce_filter_value
from data.query.spec import FilterOp, FilterSpec, TimeGrain
from presentation.spec.view_spec import EncodingChannel, ViewSpec
from server.services.dashboard_filters import GRAINS, MAX_VALUE_CHARS, bucket_end
from server.services.dashboard_filters import _iso_date as iso_date

MAX_LEVELS = 4  # below the chart's own axis


def drill_levels(query: QuerySpec, view: ViewSpec) -> list[tuple[str, str | None]]:
    """The chart's axis and the levels below it, as (field, time grain); none without a path."""
    xe = view.encoding_for(EncodingChannel.X)
    if xe is None or not view.drill:
        return []
    top = query.time_grain.get(xe.field)
    return [(xe.field, top.value if top else None)] + [(d.field, d.time_grain) for d in view.drill]


def parse_drill(params: Iterable[tuple[str, str]], chart_id: str) -> list[str]:
    """This chart's drill path from the ``dr`` parameters, in order, up to the first bad step
    (dropping one and keeping the rest would move later values onto the wrong levels)."""
    prefix = f"{chart_id}:"
    path: list[str] = []
    for key, raw in params:
        if key != "dr" or not raw.startswith(prefix):
            continue
        value = raw[len(prefix) :]
        if not value or len(value) > MAX_VALUE_CHARS or len(path) == MAX_LEVELS:
            break
        path.append(value)
    return path


def _step_filters(value: str, field: str, grain: str | None, ctype: str | None) -> list[FilterSpec]:
    """The filters one drill step adds: the clicked value, or the clicked time bucket
    (raises ValueError when the value cannot be read as the level's type)."""
    if grain in GRAINS:
        start = iso_date(value)
        if start is None:
            raise ValueError(f"'{value}' is not a date")
        end = bucket_end(start, grain)
        return [
            FilterSpec(column=field, operator=FilterOp.GTE, value=start),
            FilterSpec(column=field, operator=FilterOp.LTE, value=end),
        ]
    return [FilterSpec(column=field, operator=FilterOp.EQ, value=coerce_filter_value(value, ctype))]


def apply_drill(
    query: QuerySpec, view: ViewSpec, path: list[str], column_types: dict[str, str]
) -> tuple[QuerySpec, ViewSpec, list[str]]:
    """The chart one level down per value in ``path``: (query, view, the path actually taken).

    Each step filters its level by the clicked value, typed for its column (numbers, dates,
    booleans included). A step that cannot apply ends the drill there, so the chart never
    claims a level it does not show.
    """
    levels = drill_levels(query, view)
    filters: list[FilterSpec] = []
    taken: list[str] = []
    for value, (field, grain) in zip(path, levels[:-1], strict=False):
        try:
            filters += _step_filters(value, field, grain, column_types.get(field))
        except (TypeError, ValueError):
            break
        taken.append(value)
    if not taken:
        return query, view, []
    old = levels[0][0]
    field, grain = levels[len(taken)]
    grains: dict[str, Any] = {k: g for k, g in query.time_grain.items() if k != old}
    if grain:
        grains[field] = TimeGrain(grain)
    q = query.model_copy(
        update={
            # A level that is also the colour field is grouped once.
            "dimensions": list(dict.fromkeys(field if d == old else d for d in query.dimensions)),
            "time_grain": grains,
            "filters": [*query.filters, *filters],
            "sort": [
                s.model_copy(update={"column": field}) if s.column == old else s for s in query.sort
            ],
        }
    )
    x = EncodingChannel.X
    encodings = [
        e.model_copy(update={"field": field, "label": None}) if e.channel == x else e
        for e in view.encodings
    ]
    v = view.model_copy(update={"encodings": encodings, "time_grain": grain})
    return q, v, taken


def drill_errors(view: ViewSpec, query: QuerySpec, column_types: dict[str, str]) -> list[str]:
    """A drill path needs a chart grouped by its x axis, and levels that are fields of the
    dataset (time buckets on dates only), none named like one of the chart's values."""
    xe = view.encoding_for(EncodingChannel.X)
    if query.columns or xe is None or xe.field not in query.dimensions:
        return ["Drill-down needs a chart that groups by its x axis"]
    values = {m.output_name for m in query.measures}
    errors: list[str] = []
    for d in view.drill:
        ctype = column_types.get(d.field)
        if d.field in values:
            errors.append(f"'{d.field}' is the chart's value; drill into another field")
        elif ctype is None:
            errors.append(f"The drill path uses '{d.field}', which the dataset does not have")
        elif d.time_grain and ctype != "date":
            errors.append(f"'{d.field}' is not a date, so it has no time bucket to drill into")
    return errors
