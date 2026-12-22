"""The plan bought in NEXORA: linking, reading it again, outages and what a link may not do."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from core.clock import utcnow
from data.connectors.link import LinkError, Response
from server.app import create_app
from server.config import Settings
from server.db.models import Setting
from server.services import licensing, nexora_plan
from server.services.nexora_plan import Entitlement, NexoraPlanError, parse_entitlement
from tests.server.test_api import PASSWORD, H, setup_admin
from tests.server.test_licensing import PUB, key

API_KEY = "nxr_test_key_for_acme"


class Core:
    """NEXORA's side: answers per key, and records who asked."""

    def __init__(self) -> None:
        self.plans: dict[str, Entitlement] = {API_KEY: Entitlement("org_acme", "pro", None)}
        self.down = False
        self.calls: list[tuple[str, str]] = []

    def __call__(self, url: str, api_key: str) -> Entitlement:
        self.calls.append((url, api_key))
        if self.down:
            raise NexoraPlanError("NEXORA could not be reached. Try again in a few minutes.")
        if api_key not in self.plans:
            raise NexoraPlanError("NEXORA does not accept this API key. Create a new one.")
        return self.plans[api_key]


def _client(tmp_path: Path, core: Core, **kw: Any) -> TestClient:
    settings = Settings(env="test", data_dir=tmp_path / "var", secret_key="k" * 32,
                        base_url="http://testserver", license_public_key=PUB, **kw)
    app = create_app(settings)
    app.state.services.nexora_fetch = core
    return TestClient(app)


@pytest.fixture
def core() -> Core:
    return Core()


@pytest.fixture
def client(tmp_path: Path, core: Core) -> Iterator[TestClient]:
    with _client(tmp_path, core) as c:
        setup_admin(c)
        yield c


def _svc(c: TestClient) -> Any:
    return c.app.state.services  # type: ignore[attr-defined]


def _link(c: TestClient, api_key: str = API_KEY) -> Any:
    return c.put("/api/v1/admin/nexora", json={"api_key": api_key}, headers=H)


def _license(c: TestClient) -> dict[str, Any]:
    return c.get("/api/v1/admin/license").json()


def _age(c: TestClient, days: float) -> None:
    """Make the last answer (and try) ``days`` old."""
    with _svc(c).db.transaction() as s:
        row = s.get(Setting, nexora_plan.KEY)
        then = (utcnow() - timedelta(days=days)).isoformat()
        row.value = row.value | {"synced_at": then, "attempted_at": then}


def test_unlinked_is_community_and_contacts_nobody(client: TestClient, core: Core) -> None:
    nexora_plan.run_due(_svc(client))
    assert core.calls == []
    lic = _license(client)
    assert lic["plan"]["code"] == "community" and lic["nexora"]["linked"] is False
    assert lic["nexora"]["console_url"] == "https://console.onenexora.com"


def test_link_unlocks_the_plan_and_unlink_ends_it(client: TestClient, core: Core) -> None:
    r = _link(client, f"  {API_KEY}\n")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["plan"]["code"] == "pro" and body["source"] == "nexora"
    assert body["nexora"]["org_id"] == "org_acme"
    assert core.calls == [("https://api.onenexora.com", API_KEY)]
    assert client.post("/api/v1/workspace/api-keys", json={"name": "ci"}, headers=H).status_code == 201
    assert client.delete("/api/v1/admin/nexora", headers=H).status_code == 204
    lic = _license(client)
    assert lic["plan"]["code"] == "community" and lic["nexora"]["linked"] is False


def test_the_key_is_sealed_and_never_returned(client: TestClient) -> None:
    assert API_KEY not in _link(client).text
    assert API_KEY not in client.get("/api/v1/admin/license").text
    with _svc(client).db.transaction() as s:
        assert API_KEY not in json.dumps(s.get(Setting, nexora_plan.KEY).value)


def test_a_refused_key_is_not_stored(client: TestClient) -> None:
    r = _link(client, "nxr_someone_elses")
    assert r.status_code == 400 and "does not accept" in r.json()["error"]["message"]
    assert _license(client)["nexora"]["linked"] is False
    assert _link(client, "with\r\nX-Header: 1").status_code == 400


def test_a_failed_relink_keeps_the_working_link(client: TestClient) -> None:
    _link(client)
    assert _link(client, "nxr_someone_elses").status_code == 400
    assert _license(client)["plan"]["code"] == "pro"


def test_only_the_owner_manages_the_link(client: TestClient) -> None:
    _link(client)
    inv = client.post("/api/v1/workspace/invites", json={"email": "a2@acme.test", "role": "admin"}, headers=H).json()
    other = TestClient(client.app)
    other.post(f"/api/v1/invites/{inv['link'].rsplit('/', 1)[1]}/accept", json={"password": PASSWORD}, headers=H)
    assert _link(other).status_code == 403
    assert other.post("/api/v1/admin/nexora/sync", headers=H).status_code == 403
    assert other.delete("/api/v1/admin/nexora", headers=H).status_code == 403


def test_the_scheduler_reads_the_plan_hourly(client: TestClient, core: Core) -> None:
    _link(client)
    core.plans[API_KEY] = Entitlement("org_acme", "business", None)
    nexora_plan.run_due(_svc(client))
    assert len(core.calls) == 1  # read a moment ago
    _age(client, 1 / 23)
    nexora_plan.run_due(_svc(client))
    assert _license(client)["plan"]["code"] == "business"
    actions = [e["action"] for e in client.get("/api/v1/audit").json()["events"]]
    assert "license.link" in actions and "license.plan" in actions


def test_a_cancelled_plan_becomes_community_even_with_a_license_key(client: TestClient, core: Core) -> None:
    client.put("/api/v1/admin/license", json={"key": key("business")}, headers=H)
    assert _license(client)["plan"]["code"] == "business"
    _link(client)
    assert _license(client)["plan"]["code"] == "pro"
    core.plans[API_KEY] = Entitlement("org_acme", "community", None)
    r = client.post("/api/v1/admin/nexora/sync", headers=H)
    assert r.json()["plan"]["code"] == "community" and r.json()["status"] == "community"


def test_an_outage_keeps_the_plan_for_the_grace_period(client: TestClient, core: Core) -> None:
    _link(client)
    core.down = True
    r = client.post("/api/v1/admin/nexora/sync", headers=H)
    assert r.status_code == 400
    lic = _license(client)
    assert lic["plan"]["code"] == "pro" and lic["status"] == "active"
    assert "could not be reached" in lic["nexora"]["error"]
    _age(client, 3)
    lic = _license(client)
    assert lic["plan"]["code"] == "pro" and lic["status"] == "grace" and lic["warnings"]
    _age(client, licensing.GRACE_DAYS + 1)
    lic = _license(client)
    assert lic["plan"]["code"] == "community" and lic["status"] == "expired"
    core.down = False
    lic = client.post("/api/v1/admin/nexora/sync", headers=H).json()
    assert lic["plan"]["code"] == "pro" and lic["nexora"]["error"] is None


def test_the_paid_period_outlasts_an_outage(client: TestClient, core: Core) -> None:
    end = int((utcnow() + timedelta(days=200)).timestamp())
    core.plans[API_KEY] = Entitlement("org_acme", "pro", end)
    _link(client)
    _age(client, 60)
    assert _license(client)["plan"]["code"] == "pro"


def test_failures_are_retried_after_ten_minutes(client: TestClient, core: Core) -> None:
    _link(client)
    core.down = True
    _age(client, 1)
    for _ in range(3):
        nexora_plan.run_due(_svc(client))
    assert len(core.calls) == 2


def test_an_answer_for_a_replaced_link_is_dropped(client: TestClient, core: Core) -> None:
    _link(client)
    svc = _svc(client)

    def unlinked_meanwhile(url: str, api_key: str) -> Entitlement:
        client.delete("/api/v1/admin/nexora", headers=H)
        return Entitlement("org_acme", "business", None)

    svc.nexora_fetch = unlinked_meanwhile
    nexora_plan.sync(svc)
    assert _license(client)["plan"]["code"] == "community"


def test_the_servers_key_links_and_locks(tmp_path: Path, core: Core) -> None:
    with _client(tmp_path, core, nexora_api_key=API_KEY) as c:
        setup_admin(c)
        assert _license(c)["plan"]["code"] == "community"  # not read yet
        nexora_plan.run_due(_svc(c))
        lic = _license(c)
        assert lic["plan"]["code"] == "pro" and lic["nexora"]["env_locked"] is True
        assert _link(c).status_code == 400
        assert c.delete("/api/v1/admin/nexora", headers=H).status_code == 400
        # A new key may be another organisation's: the old plan does not carry over.
        core.plans["nxr_other"] = Entitlement("org_other", "business", None)
        _svc(c).settings.nexora_api_key = "nxr_other"
        assert _license(c)["plan"]["code"] == "community"
        nexora_plan.run_due(_svc(c))
        assert _license(c)["nexora"]["org_id"] == "org_other"
        _svc(c).settings.nexora_api_key = None
        assert _license(c)["nexora"]["linked"] is False


def test_a_changed_secret_key_asks_to_link_again(client: TestClient) -> None:
    _link(client)
    _svc(client).secret_key = "z" * 32
    r = client.post("/api/v1/admin/nexora/sync", headers=H)
    assert r.status_code == 400 and "Link the instance again" in r.json()["error"]["message"]
    assert _license(client)["plan"]["code"] == "pro"


@pytest.mark.parametrize("body", [
    b"", b"[]", b"null", b"{}", b'{"org_id": "", "plan_id": "pro"}', b'{"org_id": "o", "plan_id": 1}',
    b'{"org_id": "o", "plan_id": "pro", "current_period_end": true}',
    b'{"org_id": "o", "plan_id": "pro", "current_period_end": -1}',
    b'{"org_id": "o", "plan_id": "platinum"}',
])
def test_unreadable_answers_are_refused(body: bytes) -> None:
    with pytest.raises(NexoraPlanError):
        parse_entitlement(body)


def test_the_request_nexora_gets(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    answer = Response(200, {}, b'{"org_id": "org_acme", "product": "prism", "plan_id": "pro", '
                               b'"current_period_end": 1893456000, "complimentary": false}')

    def transport(addresses: Any, target: Any, headers: Any, *_: Any) -> Response:
        seen.append((target.host, target.path, headers))
        return answer

    monkeypatch.setattr(nexora_plan, "system_resolver", lambda host, port: ["93.184.216.34"])
    monkeypatch.setattr(nexora_plan, "https_transport", transport)
    ent = nexora_plan.fetch_entitlement("https://api.onenexora.com/", API_KEY)
    assert ent == Entitlement("org_acme", "pro", 1893456000)
    host, path, headers = seen[0]
    assert (host, path) == ("api.onenexora.com", "/v1/entitlements/prism")
    assert headers["Authorization"] == f"Bearer {API_KEY}"
    for status in (301, 401, 403, 404, 503):
        answer = Response(status)
        with pytest.raises(NexoraPlanError):
            nexora_plan.fetch_entitlement("https://api.onenexora.com", API_KEY)

    def unreachable(*_: Any) -> Response:
        raise LinkError("no route")

    monkeypatch.setattr(nexora_plan, "https_transport", unreachable)
    with pytest.raises(NexoraPlanError, match="could not be reached"):
        nexora_plan.fetch_entitlement("https://api.onenexora.com", API_KEY)
    with pytest.raises(NexoraPlanError):  # never in the clear
        nexora_plan.fetch_entitlement("http://api.onenexora.com", API_KEY)
