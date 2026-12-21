"""Sign-in with a NEXORA account: the link's checks, linking to an existing account, and refusals."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app import create_app
from server.config import Settings
from server.db.models import User
from tests.server.test_api import setup_admin
from tests.server.test_api_manage import _invite

SECRET = "nexora-test-secret-with-at-least-32-characters"


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    from tests.server.test_licensing import PUB, key

    settings = Settings(env="test", data_dir=tmp_path / "var", secret_key="k" * 32,
                        base_url="http://testserver", license_public_key=PUB,
                        license_key=key("business"), nexora_sso_secret=SECRET)
    with TestClient(create_app(settings)) as c:
        yield c


def _b64(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def link(secret: str = SECRET, header: dict[str, Any] | None = None, **claims: Any) -> str:
    now = int(time.time())
    body = {"sub": f"user_{uuid.uuid4().hex[:12]}", "email": "admin@acme.test", "name": "Ada",
            "aud": "prism", "jti": str(uuid.uuid4()), "iat": now, "exp": now + 120, **claims}
    head, payload = _b64(header or {"alg": "HS256", "typ": "JWT"}), _b64(body)
    sig = hmac.new(secret.encode(), f"{head}.{payload}".encode(), hashlib.sha256).digest()
    return f"{head}.{payload}.{base64.urlsafe_b64encode(sig).decode().rstrip('=')}"


def follow(c: TestClient, token: str) -> tuple[TestClient, str]:
    browser = TestClient(c.app)
    r = browser.get("/api/v1/auth/nexora", params={"token": token}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return browser, r.headers["location"]


def _db(c: TestClient) -> Any:
    return c.app.state.services.db  # type: ignore[attr-defined]


def test_status_says_whether_nexora_sign_in_is_on(client: TestClient, tmp_path: Path) -> None:
    assert client.get("/api/v1/setup/status").json()["nexora"] is True
    off = Settings(env="test", data_dir=tmp_path / "off", secret_key="k" * 32, base_url="http://testserver")
    with TestClient(create_app(off)) as c:
        assert c.get("/api/v1/setup/status").json()["nexora"] is False
        assert follow(c, link())[1] == "http://testserver/login?nexora_error=nexora_off"


def test_an_existing_account_signs_in_and_is_linked(client: TestClient) -> None:
    setup_admin(client)
    browser, where = follow(client, link(sub="user_ada", email="Admin@Acme.test"))
    assert where == "http://testserver/datasets"
    assert browser.get("/api/v1/auth/me").json()["user"]["email"] == "admin@acme.test"
    with _db(client).transaction() as s:
        assert s.scalars(select(User).where(User.email == "admin@acme.test")).one().nexora_user_id == "user_ada"
    # the same NEXORA user, after an email change there, still reaches the same account
    browser2, _ = follow(client, link(sub="user_ada", email="ada@elsewhere.test"))
    assert browser2.get("/api/v1/auth/me").json()["user"]["email"] == "admin@acme.test"
    # another NEXORA user with that email is refused
    assert follow(client, link(sub="user_mallory"))[1].endswith("nexora_error=nexora_other_account")


def test_nobody_gets_an_account_from_nexora_alone(client: TestClient) -> None:
    setup_admin(client)
    browser, where = follow(client, link(email="stranger@acme.test"))
    assert where.endswith("nexora_error=nexora_no_account")
    assert browser.get("/api/v1/auth/me").status_code == 401
    # once an admin has made the account (an invite accepted), NEXORA sign-in works for it
    _invite(client, "v@acme.test", "viewer")
    assert follow(client, link(email="v@acme.test"))[1].endswith("/datasets")


def test_bad_links_are_refused_and_each_works_once(client: TestClient) -> None:
    setup_admin(client)
    once = link()
    assert follow(client, once)[1].endswith("/datasets")
    assert follow(client, once)[1].endswith("nexora_error=nexora_link_invalid")
    now = int(time.time())
    for token in [link(secret="another-secret-with-at-least-32-characters!"), link(aud="aurex"),
                  link(aud=["prism"]), link(exp=now - 5), link(exp=now + 3600), link(jti="short"),
                  link(email="nope"), link(header={"alg": "none"}), "garbage"]:
        assert follow(client, token)[1].endswith("nexora_error=nexora_link_invalid"), token
    # failures count toward the sign-in limiter, like wrong passwords: ten from one client lock it out
    assert follow(client, link())[1].endswith("nexora_error=nexora_busy")


def test_a_deactivated_account_is_refused(client: TestClient) -> None:
    setup_admin(client)
    _invite(client, "gone@acme.test", "viewer")
    with _db(client).transaction() as s:
        s.scalars(select(User).where(User.email == "gone@acme.test")).one().is_active = False
    assert follow(client, link(email="gone@acme.test"))[1].endswith("nexora_error=account_deactivated")
