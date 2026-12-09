"""Mail settings (instance owner only), the test message, and invitations sent by email."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.services import email
from tests.server.test_api import H, client, setup_admin

__all__ = ["client"]

SETTINGS = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "mailer",
            "password": "s3cret", "sender": "reports@acme.test", "sender_name": "Acme Reports"}


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    sent: list[Any] = []

    def fake_send(cfg: email.SmtpSettings, msg: Any, **_: Any) -> None:
        if cfg.host == "down.example.com":
            raise email.EmailError("Could not connect to down.example.com:587 (Connection refused)")
        sent.append((cfg, msg))

    monkeypatch.setattr(email, "send", fake_send)
    return sent


def test_settings_and_test_message(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    assert client.get("/api/v1/admin/email").json()["configured"] is False
    assert client.post("/api/v1/admin/email/test", headers=H).status_code == 400  # nothing saved

    r = client.put("/api/v1/admin/email", headers=H, json=SETTINGS)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["configured"] and out["has_password"] and "password" not in out and "s3cret" not in r.text
    assert client.put("/api/v1/admin/email", headers=H, json={**SETTINGS, "port": 0}).status_code == 400

    r = client.post("/api/v1/admin/email/test", headers=H)
    assert r.status_code == 200 and r.json() == {"sent": True, "to": "admin@acme.test"}, r.text
    cfg, msg = outbox[-1]
    assert cfg.password == "s3cret" and msg["To"] == "admin@acme.test" and msg["From"] == "Acme Reports <reports@acme.test>"
    actions = [e["action"] for e in client.get("/api/v1/audit").json()["events"]]
    assert "settings.email" in actions and "email.test" in actions

    anon = TestClient(client.app)
    assert anon.get("/api/v1/admin/email").status_code == 401
    assert client.delete("/api/v1/admin/email", headers=H).status_code == 204
    assert client.get("/api/v1/admin/email").json()["configured"] is False


def test_invitations_by_email(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    r = client.post("/api/v1/workspace/invites", headers=H, json={"email": "bea@acme.test", "role": "author"})
    assert r.status_code == 201 and r.json()["emailed"] is False and "link" in r.json()  # no mail set up

    client.put("/api/v1/admin/email", headers=H, json=SETTINGS)
    r = client.post("/api/v1/workspace/invites", headers=H, json={"email": "cy@acme.test", "role": "viewer"})
    assert r.status_code == 201 and r.json()["emailed"] is True, r.text
    _, msg = outbox[-1]
    body = msg.get_body(("plain",)).get_content()
    assert msg["To"] == "cy@acme.test" and msg["Subject"] == "Ada invited you to Acme on Prism"
    assert r.json()["link"] in body and "as viewer" in body

    # Mail trouble never loses the invitation: the link is still there to copy.
    client.put("/api/v1/admin/email", headers=H, json={**SETTINGS, "host": "down.example.com"})
    r = client.post("/api/v1/workspace/invites", headers=H, json={"email": "di@acme.test", "role": "viewer"})
    assert r.status_code == 201 and r.json()["emailed"] is False and "link" in r.json()
    assert "Could not connect" in r.json()["email_error"]


def test_invitations_survive_any_mail_failure(
    client: TestClient, outbox: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_admin(client)
    client.put("/api/v1/admin/email", headers=H, json=SETTINGS)

    # The stored password cannot be decrypted (the instance key changed).
    def unreadable(token: str, key: str) -> str:
        raise email.SecretUnavailable("gone")

    readable = email.unseal
    monkeypatch.setattr(email, "unseal", unreadable)
    r = client.post("/api/v1/workspace/invites", headers=H, json={"email": "ed@acme.test", "role": "viewer"})
    assert r.status_code == 201 and r.json()["emailed"] is False and "link" in r.json(), r.text
    assert "can no longer be read" in r.json()["email_error"]
    monkeypatch.setattr(email, "unseal", readable)

    # Something unexpected inside the mail code.
    def broken(*a: Any, **k: Any) -> None:
        raise ValueError("boom")

    monkeypatch.setattr(email, "send", broken)
    r = client.post("/api/v1/workspace/invites", headers=H, json={"email": "fay@acme.test", "role": "viewer"})
    assert r.status_code == 201 and r.json()["emailed"] is False and "link" in r.json(), r.text
    assert r.json()["email_error"] == "The email could not be sent"
    pending = [i["email"] for i in client.get("/api/v1/workspace/invites").json()]
    assert {"ed@acme.test", "fay@acme.test"} <= set(pending)
