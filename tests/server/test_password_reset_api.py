"""Password resets by email: asked for on the sign-in page, or sent by an admin."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from core.clock import utcnow
from server.db.models import Invite, User
from server.services import email
from tests.server.test_api import PASSWORD, H, client, setup_admin
from tests.server.test_api_manage import _invite

__all__ = ["client"]

MAIL = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "",
        "password": "", "sender": "no-reply@acme.test", "sender_name": "Prism"}


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    sent: list[Any] = []

    def fake_send(cfg: email.SmtpSettings, msg: Any, **_: Any) -> None:
        if cfg.host == "down.example.com":
            raise email.EmailError("Could not connect to down.example.com:587 (Connection refused)")
        sent.append(msg)

    monkeypatch.setattr(email, "send", fake_send)
    return sent


def _token(msg: Any) -> str:
    text = msg.get_body(("plain",)).get_content()
    url = next(w for w in text.split() if w.startswith("http://testserver/invite/"))
    return url.rsplit("/", 1)[1]


def _forgot(c: TestClient, address: str) -> Any:
    return c.post("/api/v1/auth/forgot", headers=H, json={"email": address})


def _db(c: TestClient) -> Any:
    return c.app.state.services.db  # type: ignore[attr-defined]


def test_forgot_password_emails_a_single_use_link(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    viewer = _invite(client, "v@acme.test", "viewer")
    anon = TestClient(client.app)
    assert anon.get("/api/v1/setup/status").json()["password_reset"] is False
    r = _forgot(anon, "v@acme.test")
    assert r.status_code == 400 and "Ask a workspace admin" in r.json()["error"]["message"]

    assert client.put("/api/v1/admin/email", headers=H, json=MAIL).status_code == 200
    assert anon.get("/api/v1/setup/status").json()["password_reset"] is True

    known = _forgot(anon, "  V@Acme.test ")
    unknown = _forgot(anon, "nobody@acme.test")
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json() == {"ok": True, "expires_in_hours": 1}  # says nothing
    assert _forgot(anon, "not an address").status_code == 400
    assert len(outbox) == 1
    msg = outbox[0]
    assert msg["To"] == "v@acme.test" and msg["Subject"] == "Reset your Prism password"
    text = msg.get_body(("plain",)).get_content()
    assert "expires in 1 hour" in text and "your password stays as it is" in text
    first = _token(msg)
    assert f'href="http://testserver/invite/{first}"' in msg.get_body(("html",)).get_content()

    # Asking again voids the earlier link; neither shows up as an invitation.
    assert _forgot(anon, "v@acme.test").status_code == 202
    token = _token(outbox[-1])
    assert anon.get(f"/api/v1/invites/{first}").status_code == 404
    assert client.get("/api/v1/workspace/invites").json() == []
    info = anon.get(f"/api/v1/invites/{token}").json()
    assert info["kind"] == "self_reset" and info["email"] == "v@acme.test"

    r = anon.post(f"/api/v1/invites/{token}/accept", headers=H, json={"password": "short"})
    assert r.status_code == 400  # the password rules still apply, and the link survives
    r = anon.post(f"/api/v1/invites/{token}/accept", headers=H, json={"password": "a fresh start ok"})
    assert r.status_code == 200, r.text
    assert anon.get("/api/v1/auth/me").json()["user"]["email"] == "v@acme.test"
    assert viewer.get("/api/v1/auth/me").status_code == 401  # signed out everywhere else
    assert anon.post(f"/api/v1/invites/{token}/accept", headers=H,
                     json={"password": "again and again"}).status_code == 404  # single use
    fresh = TestClient(client.app)
    assert fresh.post("/api/v1/auth/login", headers=H,
                      json={"email": "v@acme.test", "password": PASSWORD}).status_code == 401
    assert fresh.post("/api/v1/auth/login", headers=H,
                      json={"email": "v@acme.test", "password": "a fresh start ok"}).status_code == 200

    actions = [e["action"] for e in client.get("/api/v1/audit").json()["events"]]
    assert actions.count("self_reset.create") == 2 and "self_reset.accept" in actions


def test_forgot_password_never_reopens_a_closed_account(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    _invite(client, "d@acme.test", "viewer")
    _invite(client, "e@acme.test", "viewer")
    assert client.put("/api/v1/admin/email", headers=H, json=MAIL).status_code == 200
    anon = TestClient(client.app)
    db = _db(client)

    def active(address: str, value: bool) -> None:
        with db.transaction() as s:
            u = s.scalars(select(User).where(User.email == address)).one()
            u.is_active = value

    active("d@acme.test", False)
    assert _forgot(anon, "d@acme.test").status_code == 202 and outbox == []  # disabled: no link

    # Disabled after asking: the link stops working.
    active("d@acme.test", True)
    assert _forgot(anon, "d@acme.test").status_code == 202
    token = _token(outbox[-1])
    active("d@acme.test", False)
    assert anon.get(f"/api/v1/invites/{token}").status_code == 404
    assert anon.post(f"/api/v1/invites/{token}/accept", headers=H,
                     json={"password": "let me back in"}).status_code == 404
    with db.transaction() as s:
        assert s.scalars(select(User).where(User.email == "d@acme.test")).one().is_active is False

    # Expired links and links outlived by a password change don't work either.
    assert _forgot(anon, "e@acme.test").status_code == 202
    token = _token(outbox[-1])
    with db.transaction() as s:
        s.scalars(select(Invite).where(Invite.kind == "self_reset", Invite.email == "e@acme.test")
                  ).one().expires_at = utcnow() - timedelta(minutes=1)
    assert anon.get(f"/api/v1/invites/{token}").status_code == 404

    assert _forgot(anon, "admin@acme.test").status_code == 202
    token = _token(outbox[-1])
    r = client.post("/api/v1/auth/password", headers=H,
                    json={"current_password": PASSWORD, "new_password": "changed it myself"})
    assert r.status_code == 200
    assert anon.get(f"/api/v1/invites/{token}").status_code == 404


def test_reset_signs_in_a_locked_out_account(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    _invite(client, "v@acme.test", "viewer")
    assert client.put("/api/v1/admin/email", headers=H, json=MAIL).status_code == 200
    anon = TestClient(client.app)
    wrong = {"email": "v@acme.test", "password": "not the password"}
    codes = [anon.post("/api/v1/auth/login", headers=H, json=wrong).status_code for _ in range(11)]
    assert codes[-1] == 429  # locked out: the usual reason to reset

    assert _forgot(anon, "v@acme.test").status_code == 202
    token = _token(outbox[-1])
    r = anon.post(f"/api/v1/invites/{token}/accept", headers=H, json={"password": "found my way back"})
    assert r.status_code == 200, r.text
    assert anon.get("/api/v1/auth/me").json()["user"]["email"] == "v@acme.test"


def test_forgot_password_hides_database_failures(
    client: TestClient, outbox: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    setup_admin(client)
    assert client.put("/api/v1/admin/email", headers=H, json=MAIL).status_code == 200

    def locked(*_: Any, **__: Any) -> None:
        raise OperationalError("DELETE FROM invites", {}, Exception("database is locked"))

    monkeypatch.setattr(client.app.state.services.auth, "request_reset", locked)  # type: ignore[attr-defined]
    r = _forgot(TestClient(client.app), "admin@acme.test")
    assert r.status_code == 202 and r.json() == {"ok": True, "expires_in_hours": 1} and outbox == []


def test_forgot_password_is_rate_limited(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    assert client.put("/api/v1/admin/email", headers=H, json=MAIL).status_code == 200
    anon = TestClient(client.app)
    for _ in range(5):
        assert _forgot(anon, "admin@acme.test").status_code == 202
    r = _forgot(anon, "admin@acme.test")
    assert r.status_code == 429 and "Too many password reset requests" in r.json()["error"]["message"]
    assert len(outbox) == 5
    # Another address from the same client is limited too (per client as well as per address).
    assert _forgot(anon, "someone@acme.test").status_code == 429


def test_admin_reset_link_is_emailed(client: TestClient, outbox: list[Any]) -> None:
    setup_admin(client)
    _invite(client, "v@acme.test", "viewer")
    uid = next(m["id"] for m in client.get("/api/v1/workspace/members").json() if m["email"] == "v@acme.test")
    url = f"/api/v1/workspace/members/{uid}/reset-link"

    r = client.post(url, headers=H).json()
    assert r["emailed"] is False and r["link"] and outbox == []  # no mail set up: copy the link

    assert client.put("/api/v1/admin/email", headers=H, json=MAIL).status_code == 200
    r = client.post(url, headers=H).json()
    assert r["emailed"] is True and r["expires_in_hours"] == 24
    msg = outbox[-1]
    assert msg["To"] == "v@acme.test" and msg["Subject"] == "Ada sent you a link to reset your Prism password"
    assert _token(msg) == r["link"].rsplit("/", 1)[1]
    assert "expires in 24 hours" in msg.get_body(("plain",)).get_content()
    assert client.get("/api/v1/workspace/invites").json() == []  # reset links are not invitations

    assert client.put("/api/v1/admin/email", headers=H, json={**MAIL, "host": "down.example.com"}).status_code == 200
    r = client.post(url, headers=H).json()
    assert r["emailed"] is False and "Connection refused" in r["email_error"] and r["link"]

    # Setting the password voids the other reset links, the admin's and the asked-for alike.
    links = [r["link"].rsplit("/", 1)[1]]
    assert client.put("/api/v1/admin/email", headers=H, json=MAIL).status_code == 200
    anon = TestClient(client.app)
    assert _forgot(anon, "v@acme.test").status_code == 202
    links.append(_token(outbox[-1]))
    last = client.post(url, headers=H).json()["link"].rsplit("/", 1)[1]
    assert anon.post(f"/api/v1/invites/{last}/accept", headers=H,
                     json={"password": "admin sent this"}).status_code == 200
    for t in links:
        assert anon.get(f"/api/v1/invites/{t}").status_code == 404
