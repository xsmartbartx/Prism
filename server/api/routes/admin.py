"""Instance administration: license, usage, instance info."""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from server import __version__
from server.api.deps import Principal, principal, services
from server.container import Services
from server.db.models import Setting
from server.errors import BadRequest, Forbidden
from server.services import audit, email, licensing, nexora_plan

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


class LicenseIn(BaseModel):
    key: str = Field(min_length=10, max_length=8192)


class NexoraIn(BaseModel):
    api_key: str = Field(min_length=10, max_length=500)


class EmailIn(BaseModel):
    host: str = Field(max_length=253)
    port: int = 587
    security: str = Field(default="starttls", max_length=10)
    username: str = Field(default="", max_length=254)
    # None keeps the stored password; "" removes it.
    password: str | None = Field(default=None, max_length=1000)
    sender: str = Field(max_length=254)
    sender_name: str = Field(default="Prism", max_length=80)


def _require_superadmin(p: Principal) -> None:
    if not p.user.is_superadmin:
        raise Forbidden("Only the instance owner can manage the license")


def instance_id(svc: Services) -> str:
    with svc.db.transaction() as s:
        row = s.get(Setting, "instance")
        if row is None:
            row = Setting(key="instance", value={"id": secrets.token_hex(8)})
            s.add(row)
        return str(row.value["id"])


@router.get("/license")
def get_license(
    p: Principal = Depends(principal), svc: Services = Depends(services)
) -> dict[str, Any]:
    with svc.db.transaction() as s:
        state = licensing.current_state(svc, s)
        out = state.to_dict()
        out["usage"] = licensing.usage(s)
        out["plans"] = {code: plan.to_dict() for code, plan in licensing.PLANS.items()}
        out["can_manage"] = p.user.is_superadmin
        out["instance_id"] = instance_id(svc)
        out["env_locked"] = bool(svc.settings.license_key)
        out["nexora"] = nexora_plan.public_status(svc, s)
        return out


@router.put("/nexora")
def link_nexora(
    body: NexoraIn, p: Principal = Depends(principal), svc: Services = Depends(services)
) -> dict[str, Any]:
    """Link the instance to the NEXORA organisation whose plan it runs on."""
    _require_superadmin(p)
    nexora_plan.link(svc, p.actor, body.api_key)
    return get_license(p, svc)


@router.post("/nexora/sync")
def sync_nexora(
    p: Principal = Depends(principal), svc: Services = Depends(services)
) -> dict[str, Any]:
    """Read the plan again now, for example right after buying it."""
    _require_superadmin(p)
    nexora_plan.sync(svc)
    return get_license(p, svc)


@router.delete("/nexora", status_code=204)
def unlink_nexora(p: Principal = Depends(principal), svc: Services = Depends(services)) -> None:
    _require_superadmin(p)
    nexora_plan.unlink(svc, p.actor)


@router.put("/license")
def put_license(
    body: LicenseIn, p: Principal = Depends(principal), svc: Services = Depends(services)
) -> dict[str, Any]:
    _require_superadmin(p)
    with svc.db.transaction() as s:
        state = licensing.install_key(svc, s, body.key)
        audit.record(
            s,
            p.actor,
            "license.install",
            target_type="license",
            target_id=state.license_id,
            description=f"Installed {state.plan.name} license for {state.customer}",
        )
        return state.to_dict()


@router.delete("/license", status_code=204)
def delete_license(p: Principal = Depends(principal), svc: Services = Depends(services)) -> None:
    _require_superadmin(p)
    with svc.db.transaction() as s:
        licensing.remove_key(s)
        audit.record(
            s,
            p.actor,
            "license.remove",
            target_type="license",
            description="Removed license key; Community plan applies",
        )


@router.get("/instance")
def instance(
    p: Principal = Depends(principal), svc: Services = Depends(services)
) -> dict[str, Any]:
    p.actor.require("admin")
    db_url = svc.settings.resolved_database_url
    return {
        "version": __version__,
        "instance_id": instance_id(svc),
        "database": db_url.split(":", 1)[0],
        "storage_bytes": svc.store.usage_bytes(),
        "base_url": svc.settings.base_url,
        "max_upload_mb": svc.settings.max_upload_mb,
    }


# ---------------------------------------------------------------------------
# Email (SMTP)
# ---------------------------------------------------------------------------


@router.get("/email")
def get_email(
    p: Principal = Depends(principal), svc: Services = Depends(services)
) -> dict[str, Any]:
    _require_superadmin(p)
    with svc.db.transaction() as s:
        return email.public_settings(s)


@router.put("/email")
def put_email(
    body: EmailIn, p: Principal = Depends(principal), svc: Services = Depends(services)
) -> dict[str, Any]:
    _require_superadmin(p)
    with svc.db.transaction() as s:
        try:
            out = email.save_settings(s, body.model_dump(), svc.secret_key)
        except email.EmailError as exc:
            raise BadRequest(str(exc)) from exc
        audit.record(
            s,
            p.actor,
            "settings.email",
            target_type="settings",
            target_id="smtp",
            description=f"Mail is sent through {out['host']}:{out['port']} as {out['sender']}",
            details={k: out[k] for k in ("host", "port", "security", "sender", "username")},
        )
        return out


@router.delete("/email", status_code=204)
def delete_email(p: Principal = Depends(principal), svc: Services = Depends(services)) -> None:
    _require_superadmin(p)
    with svc.db.transaction() as s:
        email.clear_settings(s)
        audit.record(
            s,
            p.actor,
            "settings.email",
            target_type="settings",
            target_id="smtp",
            description="Mail settings removed; nothing is emailed",
        )


@router.post("/email/test")
def test_email(
    p: Principal = Depends(principal), svc: Services = Depends(services)
) -> dict[str, Any]:
    """Send a test message to the signed-in owner, through the saved settings."""
    _require_superadmin(p)
    with svc.db.transaction() as s:
        cfg = email.load(s, svc.secret_key)
    if cfg is None:
        raise BadRequest("Save the mail settings first")
    msg = email.message(
        cfg,
        [p.user.email],
        "Prism test message",
        f"This is a test message from Prism at {svc.settings.base_url}.\n\n"
        "If you can read it, Prism can send email: invitations go out by mail.\n",
    )
    try:
        email.send(cfg, msg)
    except email.EmailError as exc:
        raise BadRequest(str(exc)) from exc
    with svc.db.transaction() as s:
        audit.record(
            s,
            p.actor,
            "email.test",
            target_type="settings",
            target_id="smtp",
            description=f"Sent a test message to {p.user.email}",
        )
    return {"sent": True, "to": p.user.email}
