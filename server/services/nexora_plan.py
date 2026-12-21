"""The plan bought in NEXORA: linking this instance to an organisation, and reading its plan.

Prism takes no payments. Plans are bought in the NEXORA Console; the instance is linked with an
API key from there that carries the ``prism:link`` scope, and asks
``GET {nexora_api_url}/v1/entitlements/prism`` for the organisation's plan when it is linked and
about once an hour after that. The organisation comes from the key. Only the key is sent: nothing
about the instance, its users or its data.

An outage never takes a plan away at once: the last answer counts until ``GRACE_DAYS`` after the
paid period ends (or after the last answer, whichever is later). Without a link, Prism contacts
nobody.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from core.clock import utcnow
from core.errors import ConnectorError, PrismError
from data.connectors.link import (
    LinkPolicy,
    check_url,
    checked_addresses,
    https_transport,
    system_resolver,
)
from server.db.models import Setting
from server.services import audit
from server.services.licensing import PLANS
from server.services.secrets import SecretUnavailable, seal, unseal

log = logging.getLogger("prism.nexora")

KEY = "nexora_plan"
SYNC_EVERY = timedelta(hours=1)
RETRY_EVERY = timedelta(minutes=10)
TIMEOUT_S = 10.0
MAX_BYTES = 64 * 1024  # a well-formed answer is a few hundred bytes


class NexoraPlanError(PrismError):
    """The plan could not be read from NEXORA."""


@dataclass(frozen=True)
class Entitlement:
    org_id: str
    plan_id: str
    current_period_end: int | None


def fetch_entitlement(api_url: str, api_key: str) -> Entitlement:
    """Ask NEXORA for the plan of the key's organisation. Raises NexoraPlanError.

    Uses the link importer's connection: https only, checked public addresses, verified TLS,
    one deadline, and no redirects, so the key only ever goes to the configured host.
    """
    policy = LinkPolicy(max_bytes=MAX_BYTES, timeout_s=TIMEOUT_S)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
        "User-Agent": "Prism",
    }
    try:
        target = check_url(f"{api_url.rstrip('/')}/v1/entitlements/prism")
        addresses = checked_addresses(target, policy, system_resolver)
        deadline = time.monotonic() + TIMEOUT_S
        resp = https_transport(addresses, target, headers, deadline, MAX_BYTES, policy)
    except ConnectorError as exc:
        log.warning("NEXORA could not be reached: %s", exc)
        raise NexoraPlanError("NEXORA could not be reached. Try again in a few minutes.") from exc
    if resp.status == 401:
        raise NexoraPlanError("NEXORA does not accept this API key. Create a new one.")
    if resp.status == 403:
        raise NexoraPlanError(
            "This API key may not link a Prism instance. "
            "Create one with “Allow linking a Prism instance” ticked."
        )
    if resp.status != 200 or resp.body is None:
        raise NexoraPlanError(f"NEXORA could not answer ({resp.status}). Try again later.")
    return parse_entitlement(resp.body)


def parse_entitlement(body: bytes) -> Entitlement:
    unreadable = NexoraPlanError("NEXORA sent an answer Prism cannot read. Try again later.")
    try:
        doc = json.loads(body)
        org_id, plan_id, end = doc["org_id"], doc["plan_id"], doc.get("current_period_end")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise unreadable from exc
    if not (isinstance(org_id, str) and org_id and isinstance(plan_id, str)):
        raise unreadable
    if end is not None and (type(end) is not int or not 0 <= end < 253_402_300_800):
        raise unreadable
    if plan_id not in PLANS:
        raise NexoraPlanError("NEXORA named a plan this version of Prism does not know. Upgrade.")
    return Entitlement(org_id, plan_id, end)


# ----------------------------------------------------------------------
# The stored link
# ----------------------------------------------------------------------


def _row(s: Session) -> dict[str, Any]:
    row = s.get(Setting, KEY)
    return dict(row.value) if row is not None else {}


def _save(s: Session, value: dict[str, Any]) -> None:
    row = s.get(Setting, KEY)
    if row is None:
        s.add(Setting(key=KEY, value=value))
    else:
        row.value = value
    s.flush()


def _fingerprint(api_key: str) -> str:
    """Ties a stored plan to the key it was read with."""
    return hashlib.sha256(api_key.encode()).hexdigest()


def clean_key(api_key: str) -> str:
    """A key as pasted, or an error: it goes into a request header."""
    key = api_key.strip()
    if not key or len(key) > 500 or not all(33 <= ord(ch) <= 126 for ch in key):
        raise NexoraPlanError("That is not a NEXORA API key")
    return key


def api_key(svc: Any, s: Session) -> str | None:
    """The key this instance is linked with: the server's setting, or the one pasted in."""
    if svc.settings.nexora_api_key:
        return clean_key(svc.settings.nexora_api_key)
    sealed = _row(s).get("api_key")
    return unseal(sealed, svc.secret_key) if sealed else None


@dataclass(frozen=True)
class Known:
    """The last plan NEXORA gave for the current link."""

    plan_id: str
    period_end: datetime | None
    synced_at: datetime


def is_linked(svc: Any, s: Session) -> bool:
    return bool(svc.settings.nexora_api_key or _row(s).get("api_key"))


def known(svc: Any, s: Session) -> Known | None:
    row = _row(s)
    if row.get("plan_id") not in PLANS or not row.get("synced_at"):
        return None
    env_key = svc.settings.nexora_api_key
    if env_key:
        if row.get("fingerprint") != _fingerprint(env_key.strip()):
            return None  # read with another key: maybe another organisation
    elif not row.get("api_key"):
        return None
    end = row.get("current_period_end")
    return Known(
        plan_id=row["plan_id"],
        period_end=datetime.fromtimestamp(end, UTC) if end is not None else None,
        synced_at=datetime.fromisoformat(row["synced_at"]),
    )


def public_status(svc: Any, s: Session) -> dict[str, Any]:
    """What Settings shows about the link. Never the key."""
    row, plan = _row(s), known(svc, s)
    linked = is_linked(svc, s)
    return {
        "linked": linked,
        "env_locked": bool(svc.settings.nexora_api_key),
        "org_id": row.get("org_id") if plan else None,
        "synced_at": row.get("synced_at") if plan else None,
        "error": row.get("error") if linked else None,
        "console_url": svc.settings.nexora_console_url.rstrip("/"),
    }


def _answered(row: dict[str, Any], key: str, ent: Entitlement) -> dict[str, Any]:
    now = utcnow().isoformat()
    return {
        "api_key": row.get("api_key"),
        "workspace_id": row.get("workspace_id"),  # whose audit log shows plan changes
        "fingerprint": _fingerprint(key),
        "org_id": ent.org_id,
        "plan_id": ent.plan_id,
        "current_period_end": ent.current_period_end,
        "synced_at": now,
        "attempted_at": now,
        "error": None,
    }


def link(svc: Any, actor: Any, pasted: str) -> None:
    """Link this instance with ``pasted``, once NEXORA has accepted it."""
    if svc.settings.nexora_api_key:
        raise NexoraPlanError("The link is set by PRISM_NEXORA_API_KEY on the server")
    key = clean_key(pasted)
    ent = svc.nexora_fetch(svc.settings.nexora_api_url, key)
    with svc.db.transaction() as s:
        link = {"api_key": seal(key, svc.secret_key), "workspace_id": actor.workspace_id}
        _save(s, _answered(link, key, ent))
        audit.record(
            s,
            actor,
            "license.link",
            target_type="license",
            target_id=ent.org_id,
            description=f"Linked to NEXORA organisation {ent.org_id} "
            f"({PLANS[ent.plan_id].name} plan)",
        )


def unlink(svc: Any, actor: Any) -> None:
    if svc.settings.nexora_api_key:
        raise NexoraPlanError("The link is set by PRISM_NEXORA_API_KEY on the server")
    with svc.db.transaction() as s:
        row = s.get(Setting, KEY)
        if row is None:
            return
        org_id = row.value.get("org_id")
        s.delete(row)
        audit.record(
            s,
            actor,
            "license.unlink",
            target_type="license",
            target_id=org_id,
            description="Unlinked from NEXORA",
        )


def sync(svc: Any) -> None:
    """Read the plan again. Raises NexoraPlanError after noting the failure; the plan stays."""
    try:
        with svc.db.transaction() as s:
            key = api_key(svc, s)
        if key is None:
            return
        ent = svc.nexora_fetch(svc.settings.nexora_api_url, key)
    except (NexoraPlanError, SecretUnavailable) as exc:
        message = (
            "The stored API key can no longer be read (the server's secret key changed). "
            "Link the instance again."
            if isinstance(exc, SecretUnavailable)
            else str(exc)
        )
        with svc.db.transaction() as s:
            if is_linked(svc, s):
                _save(s, _row(s) | {"attempted_at": utcnow().isoformat(), "error": message})
        raise NexoraPlanError(message) from exc
    with svc.db.transaction() as s:
        # Unlinked or linked to another organisation while NEXORA answered: that answer is void.
        if api_key(svc, s) != key:
            return
        before = known(svc, s)
        # The server's key replaces a pasted one, so removing it later leaves no old link behind.
        _save(s, _answered({} if svc.settings.nexora_api_key else _row(s), key, ent))
        if before is None or before.plan_id != ent.plan_id:
            audit.record(
                s,
                None,
                "license.plan",
                target_type="license",
                target_id=ent.org_id,
                description=f"NEXORA plan is now {PLANS[ent.plan_id].name}",
                workspace_id=_row(s).get("workspace_id"),
            )


def run_due(svc: Any) -> bool:
    """One scheduler round: read the plan if it is time. Never more than one try per round."""
    with svc.db.transaction() as s:
        if not is_linked(svc, s):
            return False
        row = _row(s)
        fresh = known(svc, s) is not None and not row.get("error")
        tried = row.get("attempted_at")
    # A changed server key is read at once; after a failure, retry sooner than hourly.
    env_key = svc.settings.nexora_api_key
    changed = bool(env_key) and row.get("fingerprint") not in (None, _fingerprint(env_key.strip()))
    wait = SYNC_EVERY if fresh else RETRY_EVERY
    if (
        tried
        and utcnow() - datetime.fromisoformat(tried) < wait
        and not (changed and not row.get("error"))
    ):
        return False
    try:
        sync(svc)
    except NexoraPlanError as exc:
        log.warning("The plan could not be read from NEXORA: %s", exc)
    return False
