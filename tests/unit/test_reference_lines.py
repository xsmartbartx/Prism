"""Reference lines: a target or the plotted average across bar, line and area charts."""

from __future__ import annotations

import re
from typing import Any

import pytest

from presentation.render.svg_renderer import SvgRenderer
from presentation.spec.view_spec import Encoding, EncodingChannel, MarkType, ViewSpec, validate_view

X = Encoding(channel=EncodingChannel.X, field="Region")
Y = Encoding(channel=EncodingChannel.Y, field="Revenue")
C = Encoding(channel=EncodingChannel.COLOR, field="Channel")
ROWS = [{"Region": r, "Revenue": v} for r, v in [("EU", 100.0), ("US", 300.0), ("APAC", 200.0)]]


def refs(svg: str) -> list[tuple[str, dict[str, str]]]:
    out = []
    for title, line in re.findall(r'<g class="ref-line"><title>([^<]+)</title><line ([^>]+)/>', svg):
        out.append((title, dict(re.findall(r'(\w+)="([^"]*)"', line))))
    return out


def render(rows: list[dict[str, Any]] = ROWS, **kw: Any) -> str:
    kw.setdefault("encodings", [X, Y])
    return SvgRenderer().render(ViewSpec(mark=kw.pop("mark", MarkType.BAR), **kw), rows)


def test_target_and_average_on_bars() -> None:
    svg = render(reference_lines=[{"value": 450, "label": "Goal"}, {"kind": "average"}])
    (goal, a), (avg, b) = refs(svg)
    assert (goal, avg) == ("Goal: 450", "Average: 200")
    assert a["y1"] == a["y2"] and b["y1"] == b["y2"] and float(a["y1"]) < float(b["y1"])  # 450 above 200
    assert ">500</text>" in svg  # the axis grew to show the target
    assert 'stroke-dasharray="6 4"' in svg


def test_horizontal_bars_get_vertical_lines() -> None:
    ((title, line),) = refs(render(orientation="horizontal", reference_lines=[{"value": 250}]))
    assert title == "Target: 250" and line["x1"] == line["x2"]


def test_lines_areas_and_stacks() -> None:
    ((title, _),) = refs(render(mark=MarkType.LINE, reference_lines=[{"kind": "average", "label": "Mean"}]))
    assert title == "Mean: 200"
    rows = [{"Region": r, "Channel": c, "Revenue": v} for r, c, v in
            [("EU", "Web", 10.0), ("EU", "Shop", 30.0), ("US", "Web", 20.0), ("US", "Shop", 60.0)]]
    ((title, _),) = refs(render(rows, mark=MarkType.AREA, encodings=[X, Y, C], stacked=True,
                                reference_lines=[{"kind": "average"}]))
    assert title == "Average: 60"  # of the stack totals 40 and 80


def test_an_explicit_axis_wins_and_hides_a_line_outside_it() -> None:
    svg = render(reference_lines=[{"value": 1000}], scales={"y": {"domain_max": 400}})
    assert refs(svg) == [] and ">1,000</text>" not in svg


def test_labels_are_escaped() -> None:
    svg = render(reference_lines=[{"value": 1, "label": "<b>&"}])
    assert "<b>&" not in svg and "&lt;b&gt;&amp;: 1" in svg


def test_checks() -> None:
    def errors(**kw: Any) -> list[str]:
        kw.setdefault("encodings", [X, Y])
        return validate_view(ViewSpec(mark=kw.pop("mark", MarkType.BAR), **kw), [])

    assert errors(reference_lines=[{"value": 5}]) == []
    assert any("for bar, line and area" in e for e in errors(mark=MarkType.PIE, reference_lines=[{"value": 5}]))
    assert any("needs a value" in e for e in errors(reference_lines=[{"kind": "value"}]))
    assert any("single series" in e for e in errors(encodings=[X, Y, C], reference_lines=[{"kind": "average"}]))
    assert errors(encodings=[X, Y, C], stacked=True, reference_lines=[{"kind": "average"}]) == []
    with pytest.raises(ValueError):
        ViewSpec(mark=MarkType.BAR, encodings=[X, Y], reference_lines=[{"value": 1}] * 4)
