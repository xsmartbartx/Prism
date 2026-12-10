"""Emailed reports through the API: scheduled, previewed, sent, paused, and kept in bounds."""

from __future__ import annotations

import io
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select

from core.clock import utcnow
from server.app import create_app
from server.config import Settings
from server.db.models import AuditEvent, ReportSchedule
from server.services import email, reports
from tests.server.test_api import PASSWORD, H, client, import_sales, setup_admin

__all__ = ["client"]

MAIL = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "",
        "password": "", "sender": "reports@acme.test", "sender_name": "Acme Reports"}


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


def _dashboard(c: TestClient) -> tuple[str, str]:
    ds = import_sales(c)["id"]
    kpi = c.post("/api/v1/charts", headers=H, json={
        "dataset_id": ds, "name": "Revenue trend",
        "query": {"dimensions": ["Order Date"], "time_grain": {"Order Date": "month"},
                  "measures": [{"column": "Revenue", "function": "sum"}]},
        "view": {"mark": "kpi", "time_grain": "month", "compare": "previous",
                 "encodings": [{"channel": "x", "field": "Order Date"},
                               {"channel": "y", "field": "Revenue"}]},
    }).json()["id"]
    bar = c.post("/api/v1/charts", headers=H, json={
        "dataset_id": ds, "name": "By order",
        "query": {"dimensions": ["Order ID"], "measures": [{"column": "Revenue", "function": "sum"}]},
        "view": {"mark": "bar", "encodings": [{"channel": "x", "field": "Order ID"},
                                              {"channel": "y", "field": "Revenue"}]},
    }).json()["id"]
    r = c.post("/api/v1/dashboards", headers=H, json={
        "name": "Sales", "filters": [{"field": "Region", "kind": "values"}],
        "layout": [{"chart_id": kpi}, {"text": "Prices rose in **March**."}, {"chart_id": bar}],
    })
    assert r.status_code == 201, r.text
    return r.json()["id"], bar


REPORT = {"subject": "Sales this week", "recipients": ["bea@acme.test", "cy@example.com"],
          "frequency": "weekly", "weekday": 0, "hour": 8, "timezone": "Europe/Warsaw",
          "params": [["fv0", "EU"]]}


def test_schedule_preview_and_send(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    did, _ = _dashboard(client)
    base = f"/api/v1/dashboards/{did}/reports"
    assert client.get(base).json() == {"reports": [], "mail_configured": False, "available": True}

    r = client.post(base, headers=H, json={**REPORT, "recipients": ["Bea <bea@acme.test>"]})
    assert r.status_code == 400 and "is not an email address" in r.text
    r = client.post(base, headers=H, json=REPORT)
    assert r.status_code == 201, r.text
    rep = r.json()
    assert rep["schedule"] == "every Monday at 08:00 (Europe/Warsaw)" and rep["owner"] == "admin@acme.test"
    assert rep["next_run_at"] is not None and rep["last_run_at"] is None

    send = f"/api/v1/reports/{rep['id']}/send"
    r = client.post(send, headers=H, json={"only_me": True})
    assert r.status_code == 400 and "Mail is not set up" in r.text
    client.put("/api/v1/admin/email", headers=H, json=MAIL)

    # A preview goes to the person asking, and leaves the schedule as it is.
    r = client.post(send, headers=H, json={"only_me": True})
    assert r.status_code == 200 and r.json()["sent"] == 1, r.text
    msg = outbox[-1]
    assert msg["To"] == "admin@acme.test" and msg["Subject"] == "Sales this week"
    assert msg["From"] == "Acme Reports <reports@acme.test>"
    text = msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    assert "Filters: Region: EU" in text and "Prices rose in **March**." in text
    assert "Prices rose in <strong>March</strong>." in html
    assert "Revenue · Mar 2026: 770.25 · No data for Feb 2026 to compare with" in text  # EU only
    assert "A-1001 | 1,200.5" in text and "A-1004" not in text  # APAC is filtered out
    assert 'href="http://testserver/dashboards/' + did + '?fv0=EU"' in html
    (part,) = list(msg.iter_attachments())
    assert part.get_filename().startswith("Sales ") and part.get_filename().endswith(".xlsx")
    book = load_workbook(io.BytesIO(part.get_content()), read_only=True)
    about = dict(tuple(row)[:2] for row in book["About"].iter_rows(values_only=True))
    assert about["Filter: Region"] == "EU" and about["By"] == "admin@acme.test (emailed report)"
    assert client.get(base).json()["reports"][0]["last_run_at"] is None

    # Sending now reaches everyone on it, one message each.
    r = client.post(send, headers=H)
    assert r.json() == {"status": "sent", "sent": 2, "to": 2, "error": None}
    assert [m["To"] for m in outbox[-2:]] == ["bea@acme.test", "cy@example.com"]
    got = client.get(base).json()
    assert got["mail_configured"] and got["reports"][0]["last_status"] == "sent"

    # One refused address does not stop the others.
    client.put(f"/api/v1/reports/{rep['id']}", headers=H,
               json={**REPORT, "recipients": ["bounce@acme.test", "bea@acme.test"]})
    r = client.post(send, headers=H)
    assert r.json()["status"] == "partial" and "bounce@acme.test: The mail server refused" in r.json()["error"]
    client.put(f"/api/v1/reports/{rep['id']}", headers=H, json={**REPORT, "recipients": ["bounce@acme.test"]})
    r = client.post(send, headers=H)
    assert r.status_code == 400 and "was not sent" in r.text

    actions = [e["action"] for e in client.get("/api/v1/audit").json()["events"]]
    assert {"report.create", "report.update", "report.send"} <= set(actions)


def _row(c: TestClient) -> ReportSchedule:
    with _svc(c).db.transaction() as s:
        row = s.scalars(select(ReportSchedule)).one()
        s.expunge(row)
        return row


def _due(c: TestClient) -> None:
    with _svc(c).db.transaction() as s:
        row = s.scalars(select(ReportSchedule)).one()
        row.next_run_at, row.lease_until = utcnow() - timedelta(minutes=1), None


def test_scheduled_runs(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    did, _ = _dashboard(client)
    client.put("/api/v1/admin/email", headers=H, json=MAIL)
    rep = client.post(f"/api/v1/dashboards/{did}/reports", headers=H, json=REPORT).json()
    svc = _svc(client)

    assert reports.run_due(svc) == 0  # not due yet
    later = utcnow() + timedelta(days=8)
    assert reports.run_due(svc, now=later) == 1
    assert [m["To"] for m in outbox] == ["bea@acme.test", "cy@example.com"]
    row = _row(client)
    assert row.last_status == "sent" and row.lease_until is None and row.failures == 0
    assert row.next_run_at is not None and row.next_run_at > utcnow()
    with svc.db.transaction() as s:
        labels = s.scalars(select(AuditEvent.actor_label).where(AuditEvent.action == "report.send")).all()
    assert labels[-1] == "admin@acme.test (report)"  # runs with its owner's access

    # A report another process is sending is left alone.
    with svc.db.transaction() as s:
        r = s.scalars(select(ReportSchedule)).one()
        r.next_run_at, r.lease_until = utcnow() - timedelta(minutes=1), utcnow() + timedelta(minutes=5)
    assert reports.run_due(svc) == 0

    # Five failures in a row pause it.
    client.put(f"/api/v1/reports/{rep['id']}", headers=H, json={**REPORT, "recipients": ["bounce@acme.test"]})
    for _ in range(reports.MAX_FAILURES):
        _due(client)
        assert reports.run_due(svc) == 1
    row = _row(client)
    assert row.enabled is False and row.next_run_at is None and "failed 5 times" in (row.last_error or "")

    # Saving it again starts it afresh; a paused one is not sent.
    r = client.put(f"/api/v1/reports/{rep['id']}", headers=H, json={**REPORT, "enabled": False})
    assert r.json()["enabled"] is False and r.json()["next_run_at"] is None
    r = client.put(f"/api/v1/reports/{rep['id']}", headers=H, json=REPORT)
    assert r.json()["enabled"] is True and _row(client).failures == 0

    # When the owner may no longer explore, the report pauses instead of sending as them.
    uid = next(m["id"] for m in client.get("/api/v1/workspace/members").json() if m["email"] == "admin@acme.test")
    with svc.db.transaction() as s:
        from server.db.models import Membership
        s.scalars(select(Membership).where(Membership.user_id == uid)).one().role = "viewer"
    _due(client)
    sent = len(outbox)
    assert reports.run_due(svc) == 1 and len(outbox) == sent
    row = _row(client)
    assert row.enabled is False and "can no longer explore" in (row.last_error or "")


def test_permissions_and_cleanup(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    did, _ = _dashboard(client)
    rep = client.post(f"/api/v1/dashboards/{did}/reports", headers=H, json=REPORT).json()

    inv = client.post("/api/v1/workspace/invites", json={"email": "vi@acme.test", "role": "viewer"}, headers=H).json()
    viewer = TestClient(client.app)
    token = inv["link"].rsplit("/", 1)[1]
    viewer.post(f"/api/v1/invites/{token}/accept", json={"name": "Vi", "password": PASSWORD}, headers=H)
    assert viewer.get(f"/api/v1/dashboards/{did}/reports").status_code == 403
    assert viewer.post(f"/api/v1/reports/{rep['id']}/send", headers=H).status_code == 403
    assert viewer.delete(f"/api/v1/reports/{rep['id']}", headers=H).status_code == 403
    assert client.get("/api/v1/dashboards/nope/reports").status_code == 404

    # Deleting the dashboard deletes its reports.
    assert client.delete(f"/api/v1/dashboards/{did}", headers=H).status_code == 204
    with _svc(client).db.transaction() as s:
        assert s.scalars(select(ReportSchedule)).all() == []


def test_not_in_the_free_plan(tmp_path: Path) -> None:
    settings = Settings(env="test", data_dir=tmp_path / "var", secret_key="k" * 32, base_url="http://testserver")
    with TestClient(create_app(settings)) as c:
        setup_admin(c)
        did, _ = _dashboard(c)
        assert c.get(f"/api/v1/dashboards/{did}/reports").json()["available"] is False
        r = c.post(f"/api/v1/dashboards/{did}/reports", headers=H, json=REPORT)
        assert r.status_code == 402 and "plan" in r.text, r.text
