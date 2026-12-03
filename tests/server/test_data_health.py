"""Data health: failing checks and failed refreshes, shown to the dataset's viewers in-app."""

from __future__ import annotations

import io

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from server.services.health import health_notes
from tests.server.test_api import CHART, H, client, import_sales, setup_admin

__all__ = ["client"]


def test_notes_in_words() -> None:
    assert health_notes("Sales", {"failing_checks": [], "refresh_failed": None}) == []
    assert health_notes("Sales", {"failing_checks": ["A", "B", "C"], "refresh_failed": {"failures": 3}}) == [
        "Sales fails 3 data checks: A; B and 1 more",
        "The last refresh of Sales failed (3 times in a row); the data may be out of date",
    ]
    assert health_notes("Sales", {"failing_checks": ["A"], "refresh_failed": {"failures": 1}}) == [
        "Sales fails 1 data check: A",
        "The last refresh of Sales failed; the data may be out of date",
    ]


def test_health_reaches_the_list_tiles_and_export(client: TestClient) -> None:
    setup_admin(client)
    ds = import_sales(client)["id"]
    sales = lambda: next(d for d in client.get("/api/v1/datasets").json() if d["id"] == ds)  # noqa: E731
    assert sales()["health"] == {"failing_checks": [], "refresh_failed": None}

    # One order has no revenue: a warning check fails on the current version.
    r = client.put(f"/api/v1/datasets/{ds}/checks", headers=H,
                   json={"checks": [{"kind": "not_empty", "column": "Revenue"}]})
    assert r.status_code == 200, r.text
    assert sales()["health"]["failing_checks"] == ["Revenue is never empty"]

    # A failed scheduled refresh shows too.
    from server.db.models import Dataset, DatasetLink

    with client.app.state.services.db.transaction() as s:  # type: ignore[attr-defined]
        ws = s.get(Dataset, ds).workspace_id
        s.add(DatasetLink(dataset_id=ds, workspace_id=ws, url="https://example.com/s.csv",
                          last_status="failed", last_error="HTTP 500", failures=2))
    assert sales()["health"]["refresh_failed"]["failures"] == 2

    chart = client.post("/api/v1/charts", headers=H, json={"dataset_id": ds, "name": "By region", **CHART}).json()
    dash = client.post("/api/v1/dashboards", headers=H, json={"name": "D", "layout": [{"chart_id": chart["id"]}]}).json()
    tile = client.get(f"/api/v1/dashboards/{dash['id']}/charts/{chart['id']}/render").json()
    assert tile["warnings"] == [
        "Sales fails 1 data check: Revenue is never empty",
        "The last refresh of Sales failed (2 times in a row); the data may be out of date",
    ]
    book = load_workbook(io.BytesIO(client.get(f"/api/v1/dashboards/{dash['id']}/export").content), read_only=True)
    about = [tuple(row) for row in book["About"].iter_rows(values_only=True)]
    assert ("By region", "Sales fails 1 data check: Revenue is never empty") in about

    # Share pages, seen outside the workspace, keep quality detail to themselves.
    share = client.post("/api/v1/shares", headers=H, json={"artifact_type": "dashboard", "artifact_id": dash["id"]}).json()
    page = TestClient(client.app).get(share["url"]).text
    assert "<svg" in page and "data check" not in page and "refresh" not in page.lower()
