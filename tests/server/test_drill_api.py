"""Drill-down through the API: a tile one level down, its path, the export note."""

from __future__ import annotations

import io

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from tests.server.test_api import H, client, import_sales, setup_admin

__all__ = ["client"]


def test_drill_down_a_tile(client: TestClient) -> None:
    setup_admin(client)
    ds = import_sales(client)["id"]
    chart = {
        "dataset_id": ds, "name": "By region",
        "query": {"dimensions": ["Region"], "measures": [{"column": "Revenue", "function": "sum"}]},
        "view": {"mark": "bar", "encodings": [{"channel": "x", "field": "Region"}, {"channel": "y", "field": "Revenue"}],
                 "drill": [{"field": "Order Date", "time_grain": "month"}, {"field": "Order ID"}]},
    }
    r = client.post("/api/v1/charts", headers=H, json=chart)
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    did = client.post("/api/v1/dashboards", headers=H, json={"name": "D", "layout": [{"chart_id": cid}]}).json()["id"]
    tile = lambda q="": client.get(f"/api/v1/dashboards/{did}/charts/{cid}/render{q}").json()  # noqa: E731

    top = tile()
    assert top["drill"] == {"levels": [{"field": "Region", "grain": None}, {"field": "Order Date", "grain": "month"},
                                       {"field": "Order ID", "grain": None}], "path": []}
    assert 'data-pick-field="Region"' in top["svg"]

    eu = tile(f"?dr={cid}:EU")
    assert eu["drill"]["path"] == ["EU"] and eu["applied"] == []
    assert 'data-pick-field="Order Date"' in eu["svg"] and 'data-pick-grain="month"' in eu["svg"]
    assert "Jan 2026" in eu["svg"] and "Feb 2026" not in eu["svg"]  # EU sold in January and March only

    jan = tile(f"?dr={cid}:EU&dr={cid}:2026-01-01")
    assert jan["drill"]["path"] == ["EU", "2026-01-01"]
    assert ">A-1001<" in jan["svg"] and ">A-1003<" in jan["svg"] and "A-1006" not in jan["svg"]

    book = load_workbook(io.BytesIO(client.get(f"/api/v1/dashboards/{did}/export?dr={cid}:EU").content), read_only=True)
    about = [tuple(row) for row in book["About"].iter_rows(values_only=True)]
    assert ("By region", "Drilled into EU") in about
    rows = list(book["By region"].iter_rows(values_only=True))
    assert rows[0][0] == "Order Date" and len(rows) == 3  # header + January + March

    for drill, message in (([{"field": "Nope"}], "does not have"), ([{"field": "Revenue"}], "is the chart's value")):
        bad = {**chart, "view": {**chart["view"], "drill": drill}}
        r = client.post("/api/v1/charts", headers=H, json=bad)
        assert r.status_code == 400 and message in r.text, r.text
    raw = {**chart, "query": {"columns": ["Region", "Revenue"]}}
    r = client.post("/api/v1/charts", headers=H, json=raw)
    assert r.status_code == 400 and "groups by its x axis" in r.text, r.text

    # An empty step in a hand-edited link ends the path; the next value does not slide up a level.
    assert tile(f"?dr={cid}:&dr={cid}:EU")["drill"]["path"] == []
