"""View Spec schema — the declarative grammar of a visual.

Per ADR-0003 D4: Visual output is defined by a View Spec — a declarative
grammar of mark, encodings, scales, guides, and formatting metadata,
referencing a query spec rather than embedding data or SQL.

Phase 0 v0: Bar, line, table; SVG target.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MarkType(str, Enum):
    """Geometric primitives a chart draws."""

    BAR = "bar"
    LINE = "line"
    TABLE = "table"
    AREA = "area"
    SCATTER = "scatter"
    PIE = "pie"
    KPI = "kpi"
    PIVOT = "pivot"  # rows (x) × columns (color) → value (y), with totals


class NumberFormat(str, Enum):
    """How measure values are displayed."""

    AUTO = "auto"
    COMPACT = "compact"
    INTEGER = "integer"
    DECIMAL = "decimal"
    PERCENT = "percent"
    CURRENCY = "currency"


class Orientation(str, Enum):
    VERTICAL = "vertical"
    HORIZONTAL = "horizontal"


class ScaleType(str, Enum):
    """How values are mapped to visual space."""

    LINEAR = "linear"
    ORDINAL = "ordinal"


class EncodingChannel(str, Enum):
    """Visual channels that data fields can be mapped to."""

    X = "x"
    Y = "y"
    COLOR = "color"
    SIZE = "size"


class Encoding(BaseModel):
    """One mapping from a data field to a visual channel."""

    channel: EncodingChannel = Field(
        description="The visual channel (x, y, color, size).",
    )
    field: str = Field(
        min_length=1,
        description="The data field (column name) to encode.",
    )
    scale_type: ScaleType = Field(
        default=ScaleType.LINEAR,
        description="How values in this channel are scaled.",
    )
    label: str | None = Field(
        default=None,
        description="Human-readable axis or legend label. Falls back to field name.",
    )


class ScaleConfig(BaseModel):
    """Configuration for a single scale (per channel)."""

    domain_min: float | None = Field(
        default=None,
        description="Override the scale minimum (e.g., force y-axis to start at 0).",
    )
    domain_max: float | None = Field(
        default=None,
        description="Override the scale maximum.",
    )
    nice: bool = Field(
        default=True,
        description="Round scale bounds to 'nice' values (e.g., 0, 100 rather than 0, 97).",
    )


class GuideConfig(BaseModel):
    """Configuration for axis guides."""

    title: str | None = Field(
        default=None,
        description="Axis title. Falls back to the encoding label or field name.",
    )
    show_ticks: bool = Field(default=True, description="Whether to show tick marks.")
    show_labels: bool = Field(default=True, description="Whether to show tick labels.")


class ReferenceLine(BaseModel):
    """A line across the value axis: a fixed value (a target, a limit) or the plotted average."""

    kind: Literal["value", "average"] = "value"
    value: float | None = Field(default=None, description="The line's value (kind 'value').")
    label: str | None = Field(
        default=None, max_length=40, description="Shown on the line; 'Target' or 'Average'."
    )


class DrillLevel(BaseModel):
    """A level below a chart's x axis to drill into: another field, or a date at a finer bucket."""

    field: str = Field(min_length=1, max_length=200)
    time_grain: str | None = Field(default=None, pattern="^(day|week|month|quarter|year)$")


class ViewSpec(BaseModel):
    """Declarative chart specification.

    A ViewSpec is a complete description of a visual: what data to show,
    how to encode it, and how to render it. It is non-Turing-complete
    and references a query spec rather than embedding data.
    """

    mark: MarkType = Field(description="The geometric primitive: bar, line, or table.")

    encodings: list[Encoding] = Field(
        min_length=1,
        description="Mappings from data fields to visual channels. "
        "At minimum, x and y are required for bar/line charts.",
    )

    scales: dict[EncodingChannel, ScaleConfig] = Field(
        default_factory=dict,
        description="Per-channel scale overrides. Missing channels get defaults.",
    )

    guides: dict[EncodingChannel, GuideConfig] = Field(
        default_factory=dict,
        description="Per-channel guide configuration (axes, legends).",
    )

    title: str | None = Field(
        default=None,
        description="Chart title. Displayed above the visualization.",
    )

    width: int = Field(
        default=800,
        description="Chart width in pixels.",
        ge=200,
        le=4000,
    )

    height: int = Field(
        default=400,
        description="Chart height in pixels.",
        ge=100,
        le=4000,
    )

    description: str | None = Field(
        default=None,
        max_length=2000,
        description="Accessible long description (rendered as <desc>).",
    )

    orientation: Orientation = Field(
        default=Orientation.VERTICAL, description="Bar direction (bar mark only)."
    )

    stacked: bool = Field(default=False, description="Stack series instead of grouping.")

    show_values: bool = Field(default=False, description="Label each mark with its value.")

    show_legend: bool = Field(default=True, description="Show a legend for multiple series.")

    number_format: NumberFormat = Field(default=NumberFormat.AUTO)

    currency: str = Field(default="USD", min_length=3, max_length=3)

    locale: str = Field(default="en_US", description="Locale for number and date labels.")

    time_grain: str | None = Field(
        default=None,
        pattern="^(day|week|month|quarter|year)$",
        description="Grain of a date x-axis, for label formatting.",
    )

    theme: str = Field(default="light", pattern="^(light|dark)$")

    max_categories: int = Field(
        default=30, ge=2, le=500, description="Cap on categories before 'Other' grouping."
    )

    totals: bool = Field(default=True, description="Pivot: show row and column totals.")

    heatmap: bool = Field(default=False, description="Pivot: shade cells by value.")

    total_function: str | None = Field(
        default=None,
        pattern="^(sum|min|max)$",
        description=(
            "Pivot: how cells combine into totals. Set by the server from the query's "
            "aggregation; empty when totals of the cells would be wrong (an average, say)."
        ),
    )

    compare: str | None = Field(
        default=None,
        pattern="^(previous|year)$",
        description=(
            "KPI over time: compare the latest period with the one before it ('previous') or "
            "with the same period a year earlier ('year'). Needs a date x encoding."
        ),
    )

    higher_is_better: bool = Field(
        default=True, description="KPI comparison: whether a rise is shown as good (green)."
    )

    sparkline: bool = Field(default=True, description="KPI over time: draw the trend line.")

    complete_periods: bool = Field(
        default=True,
        description="KPI over time: leave out the period still in progress (as of today).",
    )

    as_of: str | None = Field(
        default=None,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description=(
            "KPI over time: today's date, set by the server when complete_periods is on; "
            "periods starting on or after the one containing it are left out."
        ),
    )

    reference_lines: list[ReferenceLine] = Field(
        default_factory=list,
        max_length=3,
        description="Bar, line and area charts: lines across the value axis.",
    )

    drill: list[DrillLevel] = Field(
        default_factory=list,
        max_length=4,
        description="Bar, line and area charts: levels a dashboard click drills down into.",
    )

    model_config = ConfigDict(frozen=True)

    def encodings_for(self, channel: EncodingChannel) -> list[Encoding]:
        """All encodings on a channel (several Y encodings = several series)."""
        return [e for e in self.encodings if e.channel == channel]

    def fields(self) -> set[str]:
        return {e.field for e in self.encodings}

    def encoding_for(self, channel: EncodingChannel) -> Encoding | None:
        """Get the encoding for a given visual channel, or None."""
        for e in self.encodings:
            if e.channel == channel:
                return e
        return None


_REQUIRED: dict[MarkType, list[set[EncodingChannel]]] = {
    MarkType.BAR: [{EncodingChannel.X}, {EncodingChannel.Y}],
    MarkType.LINE: [{EncodingChannel.X}, {EncodingChannel.Y}],
    MarkType.AREA: [{EncodingChannel.X}, {EncodingChannel.Y}],
    MarkType.SCATTER: [{EncodingChannel.X}, {EncodingChannel.Y}],
    MarkType.PIE: [{EncodingChannel.X, EncodingChannel.COLOR}, {EncodingChannel.Y}],
    MarkType.KPI: [{EncodingChannel.Y}],
    MarkType.TABLE: [],
    MarkType.PIVOT: [{EncodingChannel.X}, {EncodingChannel.Y}],
}


def validate_view(spec: ViewSpec, output_columns: list[str] | set[str]) -> list[str]:
    """Static check of a view spec against the columns its query produces."""
    errors: list[str] = []
    outputs = set(output_columns)
    channels = {e.channel for e in spec.encodings}
    for alternatives in _REQUIRED[spec.mark]:
        if not channels & alternatives:
            names = " or ".join(sorted(c.value for c in alternatives))
            errors.append(f"A {spec.mark.value} chart needs a {names} encoding")
    for e in spec.encodings:
        if outputs and e.field not in outputs:
            errors.append(
                f"Encoding '{e.channel.value}' uses '{e.field}', which the query does not "
                f"return. Available: {sorted(outputs)}"
            )
    singles = [
        c
        for c in (EncodingChannel.X, EncodingChannel.COLOR, EncodingChannel.SIZE)
        if len(spec.encodings_for(c)) > 1
    ]
    for c in singles:
        errors.append(f"Only one '{c.value}' encoding is allowed")
    if len(spec.encodings_for(EncodingChannel.Y)) > 1 and spec.encoding_for(EncodingChannel.COLOR):
        errors.append("Use either several y encodings or a color encoding, not both")
    if spec.mark == MarkType.PIVOT and len(spec.encodings_for(EncodingChannel.Y)) > 1:
        errors.append("A pivot table shows one value; pick one")
    if spec.reference_lines:
        if spec.mark not in (MarkType.BAR, MarkType.LINE, MarkType.AREA):
            errors.append("Reference lines are for bar, line and area charts")
        several = len(spec.encodings_for(EncodingChannel.Y)) > 1 or bool(
            spec.encoding_for(EncodingChannel.COLOR)
        )
        for ref in spec.reference_lines:
            if ref.kind == "value" and ref.value is None:
                errors.append("A reference line needs a value")
            if ref.kind == "average" and several and not spec.stacked:
                errors.append(
                    "An average line needs a single series (or stacked series, for their totals)"
                )
    if spec.drill:
        if spec.mark not in (MarkType.BAR, MarkType.LINE, MarkType.AREA):
            errors.append("Drill-down is for bar, line and area charts")
        steps = [(d.field, d.time_grain) for d in spec.drill]
        if len(set(steps)) != len(steps):
            errors.append("A drill path visits each level once")
    if spec.mark == MarkType.KPI and spec.compare and not spec.encoding_for(EncodingChannel.X):
        errors.append("A KPI comparison needs a date field to compare periods over")
    return errors
