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
from data.query.spec import TimeGrain
from presentation.spec.view_spec import EncodingChannel, ViewSpec
from server.services.dashboard_filters import GRAINS, MAX_VALUE_CHARS, Selection, bucket_end
from server.services.dashboard_filters import _iso_date as iso_date

DRILL = -2  # Selection.index of a drill step (it belongs to no declared filter)
MAX_LEVELS = 4  # below the chart's own axis


def drill_levels(query: QuerySpec, view: ViewSpec) -> list[tuple[str, str | None]]:
    """The chart's axis and the levels below it, as (field, time grain); none without a path."""
    xe = view.encoding_for(EncodingChannel.X)
    if xe is None or not view.drill:
        return []
    top = query.time_grain.get(xe.field)
    return [(xe.field, top.value if top else None)] + [(d.field, d.time_grain) for d in view.drill]


def parse_drill(params: Iterable[tuple[str, str]], chart_id: str) -> list[str]:
    """This chart's drill path from the ``dr`` parameters, in order."""
    prefix = f"{chart_id}:"
    path = [v[len(prefix) :] for k, v in params if k == "dr" and v.startswith(prefix)]
    return [v for v in path if v and len(v) <= MAX_VALUE_CHARS][:MAX_LEVELS]


def apply_drill(
    query: QuerySpec, view: ViewSpec, path: list[str]
) -> tuple[QuerySpec, ViewSpec, list[Selection], list[str]]:
    """The chart one level down per value in ``path``: (query, view, filters, path taken)."""
    levels = drill_levels(query, view)
    selections: list[Selection] = []
    taken: list[str] = []
    for value, (field, grain) in zip(path, levels[:-1], strict=False):
        if grain in GRAINS:
            start = iso_date(value)
            if start is None:
                break
            end = bucket_end(start, grain)
            sel = Selection(DRILL, field, "date_range", field, start=start, end=end)
        else:
            sel = Selection(DRILL, field, "values", field, values=(value,))
        selections.append(sel)
        taken.append(value)
    if not taken:
        return query, view, [], []
    old = levels[0][0]
    field, grain = levels[len(taken)]
    grains: dict[str, Any] = {k: g for k, g in query.time_grain.items() if k != old}
    if grain:
        grains[field] = TimeGrain(grain)
    q = query.model_copy(
        update={
            "dimensions": [field if d == old else d for d in query.dimensions],
            "time_grain": grains,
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
    return q, v, selections, taken


def drill_errors(view: ViewSpec, column_types: dict[str, str]) -> list[str]:
    """A drill path's levels must be fields of the dataset, with time buckets on dates only."""
    errors: list[str] = []
    for d in view.drill:
        ctype = column_types.get(d.field)
        if ctype is None:
            errors.append(f"The drill path uses '{d.field}', which the dataset does not have")
        elif d.time_grain and ctype != "date":
            errors.append(f"'{d.field}' is not a date, so it has no time bucket to drill into")
    return errors
