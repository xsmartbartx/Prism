"""Data checks on datasets: run when a version loads, on demand, and when the rules change.

Results are kept on the version they ran against (``profile["checks"]``), so the dataset page
shows how its current data fares, and the audit trail of loads says how each one did.
"""

from __future__ import annotations

from typing import Any

import pyarrow as pa

from core.clock import utcnow
from data.quality.checks import Result, blocking, run_checks
from server.db.models import Dataset, DatasetVersion
from server.errors import BadRequest
from server.services.queries import version_types


def _summary(results: list[Result]) -> dict[str, Any]:
    return {"ran_at": utcnow().isoformat(), "results": [r.to_dict() for r in results]}


def _why(r: Result) -> str:
    if r.note:
        return f"{r.check} ({r.note})"
    example = f", e.g. {', '.join(r.sample[:3])}" if r.sample else ""
    return f"{r.check} ({r.failing:,} row{'s' if r.failing != 1 else ''}{example})"


def check_new_version(
    dataset: Dataset, table: pa.Table, column_types: dict[str, str]
) -> dict[str, Any] | None:
    """Run the dataset's checks on a version about to load; refuse it if a blocking one fails."""
    rules = list(dataset.checks or [])
    if not rules:
        return None
    results = run_checks(table, rules, column_types)
    failed = blocking(results)
    if failed:
        raise BadRequest(
            "Refused by data checks: "
            + "; ".join(_why(r) for r in failed)
            + ". Fix the source, or set those checks to warn."
        )
    return _summary(results)


def record_checks(version: DatasetVersion, rules: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Run rules on a stored version and keep the results on it (none: results cleared)."""
    profile = dict(version.profile or {})
    if not rules:
        profile.pop("checks", None)
        version.profile = profile
        return None
    summary = _summary(run_checks(version.parquet_path, rules, version_types(version)))
    version.profile = {**profile, "checks": summary}
    return summary
