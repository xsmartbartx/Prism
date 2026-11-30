"""Data checks through the API: defined, run, shown, and refusing a bad refresh."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.server.test_api import H, client, import_sales, setup_admin

__all__ = ["client"]

HEAD = b"Quarterly Sales Report,,,\nGenerated 2026-11-01,,,\n\nOrder ID,Region,Order Date,Revenue\n"
CHECKS = [
    {"kind": "unique", "column": "Order ID", "severity": "block"},
    {"kind": "one_of", "column": "Region", "values": ["EU", "US", "APAC"], "severity": "block"},
    {"kind": "not_empty", "column": "Revenue"},  # warn: one order has no revenue
    {"kind": "min_rows", "min": 3},
]


def _refresh(c: TestClient, ds: str, body: bytes) -> object:
    return c.post(f"/api/v1/datasets/{ds}/refresh", headers=H,
                  files={"file": ("sales.csv", HEAD + body, "text/csv")})


def test_checks(client: TestClient) -> None:
    setup_admin(client)
    ds = import_sales(client)["id"]
    r = client.put(f"/api/v1/datasets/{ds}/checks", headers=H, json={"checks": CHECKS})
    assert r.status_code == 200, r.text
    out = r.json()
    assert [c["kind"] for c in out["checks"]] == ["unique", "one_of", "not_empty", "min_rows"]
    passed = {res["check"]: res["passed"] for res in out["results"]["results"]}
    assert passed == {"Order ID is unique": True, "Region is one of EU, US, APAC": True,
                      "Revenue is never empty": False, "At least 3 rows": True}

    # The dataset carries the rules, and its current version the results.
    got = client.get(f"/api/v1/datasets/{ds}").json()
    assert len(got["checks"]) == 4
    assert len(got["current_version"]["profile"]["checks"]["results"]) == 4
    assert client.post(f"/api/v1/datasets/{ds}/checks/run", headers=H).json()["results"]["results"]

    # A refresh with a repeated order and an unknown region is refused, and nothing changes.
    version = got["current_version"]["version"]
    r = _refresh(client, ds, b"A-1,EU,2026-11-01,5\nA-1,LATAM,2026-11-02,6\nA-3,US,2026-11-03,7\n")
    assert r.status_code == 400, r.text
    message = r.json()["error"]["message"]
    assert message.startswith("Refused by data checks: Order ID is unique (2 rows, e.g. A-1)")
    assert "Region is one of EU, US, APAC (1 row, e.g. LATAM)" in message
    assert client.get(f"/api/v1/datasets/{ds}").json()["current_version"]["version"] == version

    # A clean one loads; warnings ride along on the version and in the audit log.
    r = _refresh(client, ds, b"A-1,EU,2026-11-01,5\nA-2,APAC,2026-11-02,\nA-3,US,2026-11-03,7\n")
    assert r.status_code in (200, 201), r.text
    new = client.get(f"/api/v1/datasets/{ds}").json()["current_version"]
    assert new["version"] == version + 1
    failed = [res["check"] for res in new["profile"]["checks"]["results"] if not res["passed"]]
    assert failed == ["Revenue is never empty"]
    items = client.get("/api/v1/audit").json()["events"]
    load = next(e for e in items if e["action"] == "dataset.load")
    assert load["details"]["checks"] == {"run": 4, "failed": ["Revenue is never empty"]}
    assert any(e["action"] == "dataset.checks" for e in items)

    # Bad rules are refused; removing every rule clears the results.
    bad = client.put(f"/api/v1/datasets/{ds}/checks", headers=H,
                     json={"checks": [{"kind": "between", "column": "Region", "min": 1}]})
    assert bad.status_code == 400 and "a range needs numbers or dates" in bad.text
    assert client.put(f"/api/v1/datasets/{ds}/checks", headers=H, json={"checks": []}).json()["results"] is None
    assert "checks" not in client.get(f"/api/v1/datasets/{ds}").json()["current_version"]["profile"]


def test_signed_out_cannot_edit(client: TestClient) -> None:
    setup_admin(client)
    ds = import_sales(client)["id"]
    anon = TestClient(client.app)
    assert anon.put(f"/api/v1/datasets/{ds}/checks", headers=H, json={"checks": []}).status_code == 401
