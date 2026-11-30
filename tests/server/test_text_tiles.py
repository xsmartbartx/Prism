"""Text tiles on dashboards: saved, listed, exported and shown on share pages, escaped."""

from __future__ import annotations

import io

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from tests.server.test_api import CHART, H, client, import_sales, setup_admin

__all__ = ["client"]

NOTE = "# October\nRevenue **fell** after the <script>alert(1)</script> price change.\n- [Plan](https://example.com/plan)"


def test_text_tiles(client: TestClient) -> None:
    setup_admin(client)
    sales = import_sales(client)["id"]
    chart = client.post("/api/v1/charts", headers=H, json={"dataset_id": sales, "name": "By region", **CHART}).json()
    r = client.post("/api/v1/dashboards", headers=H, json={
        "name": "Report",
        "layout": [{"text": f"  {NOTE}  ", "w": 12}, {"chart_id": chart["id"], "y": 1}],
    })
    assert r.status_code == 201, r.text
    dash = r.json()
    assert dash["layout"][0] == {"text": NOTE, "x": 0, "y": 0, "w": 12, "h": 4}  # trimmed
    full = client.get(f"/api/v1/dashboards/{dash['id']}").json()
    assert list(full["charts"]) == [chart["id"]]  # text tiles have no chart

    # The export carries the note on its About sheet.
    book = load_workbook(io.BytesIO(client.get(f"/api/v1/dashboards/{dash['id']}/export").content), read_only=True)
    about = {row[0]: row[1] for row in book["About"].iter_rows(values_only=True)}
    assert about["Note"] == NOTE

    # A share page renders the Markdown subset, escaped.
    share = client.post("/api/v1/shares", headers=H,
                        json={"artifact_type": "dashboard", "artifact_id": dash["id"]}).json()
    page = TestClient(client.app).get(share["url"]).text
    assert '<section class="tile text-tile"' in page and "<h2>October</h2>" in page
    assert "<strong>fell</strong>" in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert '<a href="https://example.com/plan" rel="noopener noreferrer" target="_blank">Plan</a>' in page
    assert "<script" not in page

    # Empty or over-long text is refused.
    for text, message in (("   ", "needs some text"), ("x" * 4001, "4000")):
        r = client.put(f"/api/v1/dashboards/{dash['id']}", headers=H,
                       json={"name": "Report", "layout": [{"text": text}]})
        assert r.status_code in (400, 422) and message in r.text, r.text
