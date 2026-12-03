"""Data health: what a dataset's viewers should know before trusting its numbers.

Two things count: data checks that the current version fails (warnings: a blocking failure
never loads), and a refresh from the dataset's link or database that failed last time it ran,
so the data may be older than its schedule promises. The dataset list shows both as badges,
dashboard tiles and print as a note, and the Excel export on its About sheet. Share pages,
seen by people outside the workspace, do not: internal quality detail stays inside.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from server.db.models import Dataset, DatasetLink, DatasetVersion

MAX_NAMED = 2  # failing checks named in a note; the rest are counted


def dataset_health(
    s: Session, ds: Dataset, version: DatasetVersion | None = None
) -> dict[str, Any]:
    """``{"failing_checks": [rule in words…], "refresh_failed": {at, failures} | None}``."""
    if version is None and ds.current_version_id:
        version = s.get(DatasetVersion, ds.current_version_id)
    run = (version.profile or {}).get("checks") if version is not None else None
    failing = [r["check"] for r in (run or {}).get("results", []) if not r.get("passed")]
    link = s.scalar(select(DatasetLink).where(DatasetLink.dataset_id == ds.id))
    refresh = None
    if link is not None and link.last_status == "failed":
        refresh = {
            "at": link.last_run_at.isoformat() if link.last_run_at else None,
            "failures": link.failures,
        }
    return {"failing_checks": failing, "refresh_failed": refresh}


def health_notes(name: str, health: dict[str, Any]) -> list[str]:
    """The health of a chart's dataset in words, for a tile or an export (none if healthy)."""
    notes: list[str] = []
    failing: list[str] = health.get("failing_checks") or []
    if failing:
        named = "; ".join(failing[:MAX_NAMED])
        more = f" and {len(failing) - MAX_NAMED} more" if len(failing) > MAX_NAMED else ""
        plural = "s" if len(failing) != 1 else ""
        notes.append(f"{name} fails {len(failing)} data check{plural}: {named}{more}")
    refresh = health.get("refresh_failed")
    if refresh:
        times = refresh.get("failures") or 1
        streak = f" ({times} times in a row)" if times > 1 else ""
        notes.append(f"The last refresh of {name} failed{streak}; the data may be out of date")
    return notes
