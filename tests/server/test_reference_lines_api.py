"""Reference lines are saved with a chart and drawn wherever it renders."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.server.test_api import CHART, H, client, import_sales, setup_admin

__all__ = ["client"]


def test_reference_lines_through_the_api(client: TestClient) -> None:
    setup_admin(client)
    ds = import_sales(client)["id"]
    view = {**CHART["view"], "reference_lines": [{"value": 2500, "label": "Goal"}, {"kind": "average"}]}
    r = client.post("/api/v1/charts", headers=H, json={"dataset_id": ds, "name": "R", **CHART, "view": view})
    assert r.status_code == 201, r.text
    chart = r.json()
    assert chart["view"]["reference_lines"][0] == {"kind": "value", "value": 2500.0, "label": "Goal"}
    svg = client.get(f"/api/v1/charts/{chart['id']}/render").text
    assert svg.count('<g class="ref-line">') == 2 and "Goal: 2,500" in svg

    bad = {**CHART["view"], "mark": "pie", "reference_lines": [{"value": 1}],
           "encodings": [{"channel": "color", "field": "Region"}, {"channel": "y", "field": "Revenue"}]}
    r = client.post("/api/v1/charts", headers=H, json={"dataset_id": ds, "name": "P", **CHART, "view": bad})
    assert r.status_code == 400 and "for bar, line and area" in r.text, r.text
