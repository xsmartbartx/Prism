"""Data alerts through the API: set on a KPI, checked as data changes, mailed on a crossing."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from core.clock import utcnow
from server.app import create_app
from server.config import Settings
from server.db.models import Alert, AuditEvent, Membership
from server.services import alerts, email
from tests.server.test_api import PASSWORD, H, client, import_sales, setup_admin

__all__ = ["client"]

MAIL = {
    "host": "smtp.example.com",
    "port": 587,
    "security": "starttls",
    "username": "",
    "password": "",
    "sender": "alerts@acme.test",
    "sender_name": "Acme",
}


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    sent: list[Any] = []

    def fake_send(cfg: email.SmtpSettings, msg: Any, **_: Any) -> None:
        if "bounce" in msg["To"]:
            raise email.EmailError("The mail server refused the recipient address")
        sent.append(msg)

    monkeypatch.setattr(email, "send", fake_send)
    return sent


def _svc(c: TestClient) -> Any:
    return c.app.state.services  # type: ignore[attr-defined]


def _charts(c: TestClient, *, compare: bool = True) -> tuple[str, str]:
    """A KPI of monthly revenue (compared with the month before), and a bar chart."""
    ds = import_sales(c)["id"]
    view: dict[str, Any] = {
        "mark": "kpi",
        "time_grain": "month",
        "encodings": [
            {"channel": "x", "field": "Order Date"},
            {"channel": "y", "field": "Revenue"},
        ],
    }
    if compare:
        view["compare"] = "previous"
    kpi = c.post(
        "/api/v1/charts",
        headers=H,
        json={
            "dataset_id": ds,
            "name": "Revenue <trend>",
            "query": {
                "dimensions": ["Order Date"],
                "time_grain": {"Order Date": "month"},
                "measures": [{"column": "Revenue", "function": "sum"}],
            },
            "view": view,
        },
    )
    assert kpi.status_code == 201, kpi.text
    bar = c.post(
        "/api/v1/charts",
        headers=H,
        json={
            "dataset_id": ds,
            "name": "By order",
            "query": {
                "dimensions": ["Order ID"],
                "measures": [{"column": "Revenue", "function": "sum"}],
            },
            "view": {
                "mark": "bar",
                "encodings": [
                    {"channel": "x", "field": "Order ID"},
                    {"channel": "y", "field": "Revenue"},
                ],
            },
        },
    )
    return kpi.json()["id"], bar.json()["id"]


def _row(c: TestClient) -> Alert:
    with _svc(c).db.transaction() as s:
        row = s.scalars(select(Alert)).one()
        s.expunge(row)
        return row


def _due(c: TestClient, **changes: Any) -> None:
    """Make the alert due again, as an hour passing would, with any changes given."""
    with _svc(c).db.transaction() as s:
        row = s.scalars(select(Alert)).one()
        row.last_checked_at = utcnow() - alerts.CHECK_EVERY - timedelta(minutes=1)
        for k, v in changes.items():
            setattr(row, k, v)


def test_alert_mails_once_on_a_crossing_and_once_when_back(
    client: TestClient, outbox: list[Any]
) -> None:
    setup_admin(client)
    kpi, _ = _charts(client)
    base = f"/api/v1/charts/{kpi}/alerts"
    got = client.get(base).json()
    assert got["alerts"] == [] and got["available"] is True and got["mail_configured"] is False
    now = got["current"]
    assert now["label"] == "Revenue" and now["period"] and now["value"] > 0 and now["can_change"]
    value = now["value"]

    body = {
        "operator": "below",
        "threshold": value + 1,
        "recipients": ["Bea@acme.test", "cy@example.com", "bea@acme.test"],
    }
    r = client.post(base, headers=H, json=body)
    assert r.status_code == 201, r.text
    al = r.json()
    assert al["recipients"] == ["Bea@acme.test", "cy@example.com"] and al["state"] == "unknown"
    assert al["description"].startswith("Revenue is below ")

    # Not mailed without mail set up: the crossing is kept for the next check.
    svc = _svc(client)
    assert alerts.run_due(svc) == 1 and outbox == []
    row = _row(client)
    assert (
        row.state == "unknown"
        and row.failures == 1
        and "Mail is not set up" in (row.last_error or "")
    )

    client.put("/api/v1/admin/email", headers=H, json=MAIL)
    _due(client)
    assert alerts.run_due(svc) == 1
    assert [m["To"] for m in outbox] == ["Bea@acme.test", "cy@example.com"]
    msg = outbox[0]
    assert msg["Subject"].startswith("Alert: Revenue is below ")
    text = msg.get_body(("plain",)).get_content()
    assert f"http://testserver/charts/{kpi}" in text and "Revenue <trend>" in text
    assert "&lt;trend&gt;" in msg.get_body(("html",)).get_content()
    row = _row(client)
    assert row.state == "triggered" and row.failures == 0 and row.last_error is None
    assert row.last_value == pytest.approx(value) and row.last_notified_at is not None

    # Checked recently and the data has not changed: not due. Still below an hour later: no mail.
    assert alerts.run_due(svc) == 0
    _due(client)
    assert alerts.run_due(svc) == 1 and len(outbox) == 2

    # New data is checked at once; back above the threshold mails "back to normal".
    _due(client, last_checked_at=utcnow(), data_version="an older version", threshold=value - 1)
    assert alerts.run_due(svc) == 1 and len(outbox) == 4
    assert outbox[-1]["Subject"].startswith("Back to normal: no longer Revenue is below ")
    assert _row(client).state == "ok"

    # Without "tell me when it's back", going back is silent.
    _due(client, state="triggered", notify_recovery=False)
    assert alerts.run_due(svc) == 1 and len(outbox) == 4 and _row(client).state == "ok"

    with svc.db.transaction() as s:
        events = s.scalars(select(AuditEvent).where(AuditEvent.action.like("alert.%"))).all()
        actions = [e.action for e in events]
        labels = {e.actor_label for e in events if e.action == "alert.triggered"}
    assert {"alert.create", "alert.triggered", "alert.recovered"} <= set(actions)
    assert labels == {"admin@acme.test (alert)"}  # runs with its owner's access

    # Saving starts it afresh (and checks at the next round).
    r = client.put(f"/api/v1/alerts/{al['id']}", headers=H, json={**body, "enabled": False})
    assert r.json()["enabled"] is False and r.json()["state"] == "unknown"
    assert alerts.run_due(svc) == 0  # paused ones are not checked
    assert client.delete(f"/api/v1/alerts/{al['id']}", headers=H).status_code == 204
    assert client.get(base).json()["alerts"] == []


def test_change_alerts_and_what_can_be_watched(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    kpi, bar = _charts(client)
    client.put("/api/v1/admin/email", headers=H, json=MAIL)
    now = client.get(f"/api/v1/charts/{kpi}/alerts").json()["current"]
    base = f"/api/v1/charts/{kpi}/alerts"
    assert now["change"] == pytest.approx(-82.087, abs=0.01) and now["change_text"] == "-82.1%"
    body = {
        "measure": "change",
        "operator": "below",
        "threshold": -50,
        "recipients": ["bea@acme.test"],
    }
    al = client.post(base, headers=H, json=body).json()
    assert al["description"] == "The change in Revenue is below -50%"
    assert alerts.run_due(_svc(client)) == 1 and len(outbox) == 1
    assert outbox[0]["Subject"] == "Alert: the change in Revenue is below -50%"
    assert "(-82.1% vs Feb 2026)" in outbox[0].get_body(("plain",)).get_content()

    r = client.post(
        f"/api/v1/charts/{bar}/alerts",
        headers=H,
        json={"operator": "above", "threshold": 1, "recipients": ["bea@acme.test"]},
    )
    assert r.status_code == 400 and "KPI" in r.json()["error"]["message"]
    for bad in (
        {"threshold": float("1e16")},
        {"recipients": []},
        {"recipients": ["not an address"]},
    ):
        r = client.post(
            base,
            headers=H,
            json={"operator": "above", "threshold": 1, "recipients": ["bea@acme.test"], **bad},
        )
        assert r.status_code in (400, 422), bad


def test_change_needs_a_comparison(client: TestClient) -> None:
    setup_admin(client)
    kpi, _ = _charts(client, compare=False)
    base = f"/api/v1/charts/{kpi}/alerts"
    assert client.get(base).json()["current"]["can_change"] is False
    r = client.post(
        base,
        headers=H,
        json={
            "measure": "change",
            "operator": "below",
            "threshold": -10,
            "recipients": ["bea@acme.test"],
        },
    )
    assert r.status_code == 400 and "Compare with" in r.json()["error"]["message"]


def test_failures_pause_and_owner_access(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    kpi, _ = _charts(client)
    client.put("/api/v1/admin/email", headers=H, json=MAIL)
    value = client.get(f"/api/v1/charts/{kpi}/alerts").json()["current"]["value"]
    body = {"operator": "below", "threshold": value + 1, "recipients": ["bounce@acme.test"]}
    al = client.post(f"/api/v1/charts/{kpi}/alerts", headers=H, json=body).json()
    svc = _svc(client)
    for i in range(alerts.MAX_FAILURES):
        if i:
            _due(client)
        assert alerts.run_due(svc) == 1
    row = _row(client)
    assert (
        row.enabled is False
        and "failed 5 times" in (row.last_error or "")
        and row.state == "unknown"
    )

    # When the owner may no longer explore, it pauses instead of checking as them.
    client.put(
        f"/api/v1/alerts/{al['id']}", headers=H, json={**body, "recipients": ["bea@acme.test"]}
    )
    with svc.db.transaction() as s:
        s.scalars(select(Membership)).one().role = "viewer"
    assert alerts.run_due(svc) == 1 and outbox == []
    row = _row(client)
    assert row.enabled is False and "can no longer explore" in (row.last_error or "")


def test_permissions_and_cleanup(client: TestClient) -> None:
    setup_admin(client)
    kpi, _ = _charts(client)
    al = client.post(
        f"/api/v1/charts/{kpi}/alerts",
        headers=H,
        json={"operator": "above", "threshold": 1, "recipients": ["bea@acme.test"]},
    ).json()
    inv = client.post(
        "/api/v1/workspace/invites", json={"email": "vi@acme.test", "role": "viewer"}, headers=H
    ).json()
    viewer = TestClient(client.app)
    viewer.post(
        f"/api/v1/invites/{inv['link'].rsplit('/', 1)[1]}/accept",
        json={"name": "Vi", "password": PASSWORD},
        headers=H,
    )
    assert viewer.get(f"/api/v1/charts/{kpi}/alerts").status_code == 403
    assert viewer.delete(f"/api/v1/alerts/{al['id']}", headers=H).status_code == 403
    assert client.get("/api/v1/charts/nope/alerts").status_code == 404
    assert client.delete(f"/api/v1/charts/{kpi}", headers=H).status_code == 204
    with _svc(client).db.transaction() as s:
        assert s.scalars(select(Alert)).all() == []  # deleting the chart deletes its alerts


def test_not_in_the_free_plan(tmp_path: Path) -> None:
    settings = Settings(
        env="test", data_dir=tmp_path / "var", secret_key="k" * 32, base_url="http://testserver"
    )
    with TestClient(create_app(settings)) as c:
        setup_admin(c)
        kpi, _ = _charts(c)
        assert c.get(f"/api/v1/charts/{kpi}/alerts").json()["available"] is False
        r = c.post(
            f"/api/v1/charts/{kpi}/alerts",
            headers=H,
            json={"operator": "above", "threshold": 1, "recipients": ["bea@acme.test"]},
        )
        assert r.status_code == 402 and "plan" in r.text, r.text
