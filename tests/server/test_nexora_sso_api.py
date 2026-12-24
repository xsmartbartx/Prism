"""Sign-in with a NEXORA account: the link's checks, linking to an existing account, and refusals."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app import create_app
from server.config import Settings
from server.db.models import User
from server.services import nexora_sso
from tests.server.test_api import setup_admin
from tests.server.test_api_manage import _invite

SECRET = "nexora-test-secret-with-at-least-32-characters"

COOKIE = "prism_nexora_state"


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


def start(c: TestClient) -> tuple[TestClient, str]:
    """A browser that has just started a sign-in, and the state it was given."""
    browser = TestClient(c.app)
    r = browser.get("/api/v1/auth/nexora", follow_redirects=False)
    assert r.status_code == 303, r.text
    return browser, parse_qs(urlsplit(r.headers["location"]).query)["state"][0]


def finish(browser: TestClient, token: str, state: str) -> str:
    r = browser.get("/api/v1/auth/nexora", params={"token": token, "state": state}, follow_redirects=False)
    assert r.status_code == 303, r.text
    # the state counts once: its cookie is cleared in every outcome
    assert any(h.startswith(f'{COOKIE}=""; ') and "Max-Age=0" in h for h in r.headers.get_list("set-cookie"))
    assert COOKIE not in browser.cookies
    return r.headers["location"]


def follow(c: TestClient, secret: str = SECRET, header: dict[str, Any] | None = None,
           **claims: Any) -> tuple[TestClient, str]:
    """The whole way: start here, come back from NEXORA with a link that carries the same state."""
    browser, state = start(c)
    return browser, finish(browser, link(secret, header, **{"state": state, **claims}), state)


def _db(c: TestClient) -> Any:
    return c.app.state.services.db  # type: ignore[attr-defined]


def test_status_says_whether_nexora_sign_in_is_on(client: TestClient, tmp_path: Path) -> None:
    assert client.get("/api/v1/setup/status").json()["nexora"] is True
    off = Settings(env="test", data_dir=tmp_path / "off", secret_key="k" * 32, base_url="http://testserver")
    with TestClient(create_app(off)) as c:
        assert c.get("/api/v1/setup/status").json()["nexora"] is False
        for params in ({"token": link()}, {"token": link(state="s" * 43), "state": "s" * 43}):
            r = c.get("/api/v1/auth/nexora", params=params, follow_redirects=False)
            assert r.headers["location"] == "http://testserver/login?nexora_error=nexora_off"


def test_an_existing_account_signs_in_and_is_linked(client: TestClient) -> None:
    setup_admin(client)
    browser, where = follow(client, sub="user_ada", email="Admin@Acme.test")
    assert where == "http://testserver/datasets"
    assert browser.get("/api/v1/auth/me").json()["user"]["email"] == "admin@acme.test"
    with _db(client).transaction() as s:
        assert s.scalars(select(User).where(User.email == "admin@acme.test")).one().nexora_user_id == "user_ada"
    # the same NEXORA user, after an email change there, still reaches the same account
    browser2, _ = follow(client, sub="user_ada", email="ada@elsewhere.test")
    assert browser2.get("/api/v1/auth/me").json()["user"]["email"] == "admin@acme.test"
    # another NEXORA user with that email is refused
    assert follow(client, sub="user_mallory")[1].endswith("nexora_error=nexora_other_account")


def test_nobody_gets_an_account_from_nexora_alone(client: TestClient) -> None:
    setup_admin(client)
    browser, where = follow(client, email="stranger@acme.test")
    assert where.endswith("nexora_error=nexora_no_account")
    assert browser.get("/api/v1/auth/me").status_code == 401
    # once an admin has made the account (an invite accepted), NEXORA sign-in works for it
    _invite(client, "v@acme.test", "viewer")
    assert follow(client, email="v@acme.test")[1].endswith("/datasets")


def test_bad_links_are_refused_and_each_works_once(client: TestClient) -> None:
    setup_admin(client)
    once = str(uuid.uuid4())
    assert follow(client, jti=once)[1].endswith("/datasets")
    assert follow(client, jti=once)[1].endswith("nexora_error=nexora_link_invalid")
    now = int(time.time())
    bad: list[dict[str, Any]] = [
        {"secret": "another-secret-with-at-least-32-characters!"}, {"aud": "aurex"}, {"aud": ["prism"]},
        {"exp": now - 5}, {"exp": now + 3600}, {"jti": "short"}, {"email": "nope"}, {"header": {"alg": "none"}}]
    for case in bad:
        assert follow(client, **case)[1].endswith("nexora_error=nexora_link_invalid"), case
    browser, state = start(client)
    assert finish(browser, "garbage", state).endswith("nexora_error=nexora_link_invalid")
    # failures count toward the sign-in limiter, like wrong passwords: ten from one client lock it out
    assert follow(client)[1].endswith("nexora_error=nexora_busy")


def test_a_link_without_a_state_only_starts_a_sign_in(client: TestClient, tmp_path: Path) -> None:
    setup_admin(client)
    browser = TestClient(client.app)
    r = browser.get("/api/v1/auth/nexora", params={"token": link(), "next": "https://evil.example.com"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert re.fullmatch(r"https://account\.onenexora\.com/sso/prism\?state=[A-Za-z0-9_-]{43}", r.headers["location"])
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=") and "Max-Age=600" in cookie and "Path=/" in cookie
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Secure" not in cookie
    assert browser.get("/api/v1/auth/me").status_code == 401
    https = Settings(env="test", data_dir=tmp_path / "https", secret_key="k" * 32,
                     base_url="https://prism.example.test", nexora_sso_secret=SECRET)
    with TestClient(create_app(https), base_url="https://prism.example.test") as c:
        cookie = c.get("/api/v1/auth/nexora", follow_redirects=False).headers["set-cookie"]
        assert cookie.startswith("__Host-prism_nexora_state=") and "Secure" in cookie and "Domain" not in cookie


def test_a_sign_in_completes_only_in_the_browser_that_started_it(client: TestClient) -> None:
    setup_admin(client)

    def refused(browser: TestClient, token: str, state: str) -> None:
        assert finish(browser, token, state).endswith("/login?nexora_error=nexora_link_invalid")
        assert browser.get("/api/v1/auth/me").status_code == 401

    other = "x" * 43
    browser, state = start(client)
    refused(browser, link(state=other), other)  # another browser's state
    refused(browser, link(state=state), state)  # the refusal cleared the cookie
    browser, state = start(client)
    refused(browser, link(), state)  # a token without the claim
    browser, state = start(client)
    refused(browser, link(state=other), state)  # a token for another state
    browser, _ = start(client)
    refused(browser, link(state=""), "")
    _, state = start(client)
    refused(TestClient(client.app), link(state=state), state)  # no cookie


def test_a_deactivated_account_is_refused(client: TestClient) -> None:
    setup_admin(client)
    _invite(client, "gone@acme.test", "viewer")
    with _db(client).transaction() as s:
        s.scalars(select(User).where(User.email == "gone@acme.test")).one().is_active = False
    assert follow(client, email="gone@acme.test")[1].endswith("nexora_error=account_deactivated")


@pytest.mark.parametrize(("configured", "expected"), [
    ("https://a.example/sso/prism", "https://a.example/sso/prism?state=s1"),
    ("https://a.example/sso/prism?tenant=acme&state=old#top", "https://a.example/sso/prism?tenant=acme&state=s1"),
])
def test_the_state_goes_into_the_query_of_the_configured_address(configured: str, expected: str) -> None:
    assert nexora_sso.start_url(configured, "s1") == expected
