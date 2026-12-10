"""A dashboard's content as data: each tile's rows, its notes, and the filters that shaped it.

The Excel export and emailed reports both read a dashboard through here, so a report shows
exactly what the export (and the dashboard itself) would.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from presentation.spec.view_spec import ViewSpec
from server.db.models import Dashboard, Dataset
from server.services.context import Actor
from server.services.dashboard_filters import (
    PRESETS,
    Selection,
    parse_cross_filter,
    parse_selections,
)
from server.services.drill import parse_drill
from server.services.health import dataset_health, health_notes


@dataclass(frozen=True)
class ChartPart:
    chart_id: str
    name: str
    columns: list[str]
    rows: list[dict[str, Any]]
    view: ViewSpec
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TextPart:
    text: str


@dataclass(frozen=True)
class DashboardContent:
    dashboard_id: str
    name: str
    description: str
    parts: list[ChartPart | TextPart]
    selections: list[Selection]

    @property
    def charts(self) -> list[ChartPart]:
        return [p for p in self.parts if isinstance(p, ChartPart)]

    @property
    def texts(self) -> list[str]:
        return [p.text for p in self.parts if isinstance(p, TextPart)]


def chart_notes(s: Any, dataset_id: str) -> list[str]:
    """What a tile's viewers should know about its data (failing checks, a failed refresh)."""
    ds = s.get(Dataset, dataset_id)
    return health_notes(ds.name, dataset_health(s, ds)) if ds is not None else []


def selection_text(sel: Selection) -> str:
    if sel.kind == "values":
        return ", ".join(sel.values)
    start = sel.start.isoformat() if sel.start else "…"
    end = sel.end.isoformat() if sel.end else "…"
    if sel.preset:
        return f"{PRESETS[sel.preset]} ({start} to {end})"
    return f"{start} to {end}"


def collect(
    svc: Any, s: Any, a: Actor, d: Dashboard, params: Iterable[tuple[str, str]]
) -> DashboardContent:
    """Every tile in reading order, narrowed by the filters, cross-filter and drill paths in
    ``params`` (the dashboard's query parameters), as the dashboard shows them."""
    items = list(params)
    selections = parse_selections(d.filters or [], items)
    cross, source = parse_cross_filter(items)
    parts: list[ChartPart | TextPart] = []
    seen: set[str] = set()
    for tile in sorted(d.layout, key=lambda t: (t.get("y", 0), t.get("x", 0))):
        chart_id = tile.get("chart_id")
        if not chart_id and tile.get("text"):
            parts.append(TextPart(str(tile["text"])))
            continue
        if not chart_id or chart_id in seen:
            continue
        seen.add(chart_id)
        chart = svc.artifacts.get_chart(s, a, chart_id)
        sels = [*selections, *([cross] if cross is not None and source != chart_id else [])]
        path = parse_drill(items, chart_id)
        r = svc.artifacts.render_chart(s, a, chart, selections=sels, drill=path)
        notes: list[str] = []
        if r.drill_path:
            notes.append("Drilled into " + " › ".join(r.drill_path))
        if r.skipped:
            notes.append("Not filtered by " + ", ".join(r.skipped))
        notes += chart_notes(s, chart.dataset_id)
        parts.append(
            ChartPart(
                chart_id=chart_id,
                name=chart.name,
                columns=list(r.outcome.result.columns),
                rows=list(r.outcome.result.rows),
                view=r.view,
                notes=notes,
            )
        )
    return DashboardContent(
        dashboard_id=d.id,
        name=d.name,
        description=d.description or "",
        parts=parts,
        selections=[*selections, *([cross] if cross is not None else [])],
    )


def summary(content: DashboardContent, *, by: str, at: datetime) -> list[tuple[str, str]]:
    """The *About* lines of a workbook: what, when, by whom, filtered how, and the notes."""
    out = [
        ("Dashboard", content.name),
        ("Exported", at.strftime("%Y-%m-%d %H:%M UTC")),
        ("By", by),
    ]
    out += [(f"Filter: {sel.label}", selection_text(sel)) for sel in content.selections]
    out += [(c.name, note) for c in content.charts for note in c.notes]
    texts = content.texts
    out += [(f"Note {i}" if len(texts) > 1 else "Note", t) for i, t in enumerate(texts, 1)]
    return out


def workbook(content: DashboardContent, *, by: str, at: datetime) -> bytes:
    from presentation.export import to_xlsx_workbook

    sheets = [(c.name, c.columns, c.rows) for c in content.charts]
    return to_xlsx_workbook(sheets, summary=summary(content, by=by, at=at))
