"""Setup, sign-in, session and profile endpoints."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from core.errors import PrismError
from server.api.deps import (
    SESSION_COOKIE,
    Principal,
    client_ip,
    optional_principal,
    principal,
    services,
)
from server.api.serializers import user_out, workspace_out
from server.container import Services
from server.errors import BadRequest, Unauthorized
from server.services import account_mail, audit, email, nexora_sso
from server.services.auth import SELF_RESET_HOURS, AuthService, IssuedReset

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["auth"])


class SetupIn(BaseModel):
    email: str = Field(max_length=320)
    name: str = Field(default="", max_length=200)
    password: str = Field(max_length=256)
    workspace_name: str = Field(default="My workspace", max_length=200)


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ForgotIn(BaseModel):
    email: str = Field(max_length=320)


class AcceptIn(BaseModel):
    name: str = Field(default="", max_length=200)
    password: str = Field(max_length=256)


def _set_cookie(response: Response, svc: Services, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=svc.settings.session_hours * 3600,
        httponly=True,
        secure=svc.settings.secure_cookies,
        samesite="lax",
        path="/",
    )


def me_payload(p: Principal) -> dict[str, Any]:
    return {
        "user": user_out(p.user),
        "workspace": workspace_out(
            next(ws for ws, _ in p.memberships if ws.id == p.actor.workspace_id),
            p.actor.role.value,
        ),
        "workspaces": [workspace_out(ws, role.value) for ws, role in p.memberships],
        "role": p.actor.role.value,
        "via": p.actor.via,
    }


@router.get("/setup/status")
def setup_status(svc: Services = Depends(services)) -> dict[str, Any]:
    with svc.db.transaction() as s:
        return {
            "needs_setup": AuthService.needs_setup(s),
            # The sign-in page offers "Forgot your password?" only when it can email a link.
            "password_reset": email.is_configured(s),
            # ... and "Continue with NEXORA" only when this server accepts it.
            "nexora": nexora_sso.enabled(svc.settings.nexora_sso_secret),
        }


@router.post("/setup", status_code=201)
def setup(
    body: SetupIn, request: Request, response: Response, svc: Services = Depends(services)
) -> dict[str, Any]:
    with svc.db.transaction() as s:
        user, ws = svc.auth.setup(
            s,
            email=body.email,
            name=body.name,
            password=body.password,
            workspace_name=body.workspace_name,
        )
    with svc.db.transaction() as s:
        issued = svc.auth.login(
            s,
            user.email,
            body.password,
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
    _set_cookie(response, svc, issued.token)
    return {"user": user_out(user), "workspace": workspace_out(ws, "admin")}


@router.post("/auth/login")
def login(
    body: LoginIn, request: Request, response: Response, svc: Services = Depends(services)
) -> dict[str, Any]:
    s = svc.db.session()
    try:
        issued = svc.auth.login(
            s,
            body.email,
            body.password,
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
        s.commit()
    except Unauthorized:
        s.commit()  # keep the failed-attempt audit record
        raise
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    _set_cookie(response, svc, issued.token)
    return {"ok": True}


@router.get("/auth/nexora")
def sign_in_with_nexora(
    request: Request,
    token: str = "",
    state: str | None = None,
    svc: Services = Depends(services),
) -> RedirectResponse:
    """The NEXORA account app sends signed-in NEXORA users here with a one-time link.

    A browser navigation, so every outcome is a redirect: into Prism, or back to the sign-in page
    with a code (the page has its own text for each, so a link cannot put words there).

    Without ``state`` nothing has started in this browser yet: the token is not used, and the
    browser goes to the account app with a new state.
    """
    if state is None and nexora_sso.enabled(svc.settings.nexora_sso_secret):
        return _start_nexora_sign_in(svc)
    response = _finish_nexora_sign_in(request, svc, token, state or "")
    secure = svc.settings.secure_cookies
    response.delete_cookie(  # a state counts once, whatever the outcome
        nexora_sso.state_cookie(secure), path="/", secure=secure, httponly=True, samesite="lax"
    )
    return response


def _start_nexora_sign_in(svc: Services) -> RedirectResponse:
    state = nexora_sso.new_state()
    secure = svc.settings.secure_cookies
    response = RedirectResponse(
        nexora_sso.start_url(svc.settings.nexora_sign_in_url, state),
        303,
        headers={"Cache-Control": "no-store"},
    )
    response.set_cookie(
        nexora_sso.state_cookie(secure),
        state,
        max_age=nexora_sso.STATE_TTL,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )
    return response


def _finish_nexora_sign_in(
    request: Request, svc: Services, token: str, state: str
) -> RedirectResponse:
    base = svc.settings.base_url.rstrip("/")
    ip = client_ip(request)
    s = svc.db.session()
    try:
        svc.auth.limiter.check(f"ip:{ip}")
        user = nexora_sso.account_for(
            s,
            token[:4096],
            svc.settings.nexora_sso_secret,
            state=state,
            started=request.cookies.get(
                nexora_sso.state_cookie(svc.settings.secure_cookies), ""
            ),
        )
        issued = svc.auth.start_session(
            s, user, ip=ip, user_agent=request.headers.get("user-agent")
        )
        s.commit()
    except PrismError as error:
        s.rollback()
        svc.auth.limiter.fail(f"ip:{ip}")
        with svc.db.transaction() as s2:
            audit.record(s2, None, "auth.login_failed", description="NEXORA sign-in refused",
                         details={"ip": ip, "reason": error.code})
        code = (
            error.code
            if error.code.startswith(("nexora_", "account_"))
            else "nexora_busy" if error.code == "TooManyRequests" else "nexora_link_invalid"
        )
        return RedirectResponse(f"{base}/login?nexora_error={quote(code)}", 303)
    finally:
        s.close()
    response = RedirectResponse(f"{base}/datasets", 303)
    _set_cookie(response, svc, issued.token)
    return response


@router.post("/auth/logout")
def logout(
    request: Request, response: Response, svc: Services = Depends(services)
) -> dict[str, Any]:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        with svc.db.transaction() as s:
            svc.auth.logout(s, token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(p: Principal | None = Depends(optional_principal)) -> dict[str, Any]:
    if p is None:
        raise Unauthorized("Sign in required")
    return me_payload(p)


@router.patch("/auth/me")
def update_profile(
    body: ProfileIn, p: Principal = Depends(principal), svc: Services = Depends(services)
) -> dict[str, Any]:
    from server.db.models import User

    with svc.db.transaction() as s:
        u = s.get(User, p.user.id)
        assert u is not None
        u.name = body.name.strip()
        return user_out(u)


@router.post("/auth/password")
def change_password(
    body: PasswordIn, p: Principal = Depends(principal), svc: Services = Depends(services)
) -> dict[str, Any]:
    from server.db.models import User

    with svc.db.transaction() as s:
        u = s.get(User, p.user.id)
        assert u is not None
        svc.auth.change_password(s, u, body.current_password, body.new_password, p.session_token)
    return {"ok": True}


def _send_reset(cfg: email.SmtpSettings, issued: IssuedReset, url: str) -> None:
    try:
        email.send(cfg, account_mail.reset_message(cfg, issued.email, url, hours=SELF_RESET_HOURS))
    except email.EmailError as exc:
        log.warning("Password reset email failed: %s", exc)
    except Exception:
        log.exception("Password reset email failed")


@router.post("/auth/forgot", status_code=202)
def forgot_password(
    body: ForgotIn,
    request: Request,
    tasks: BackgroundTasks,
    svc: Services = Depends(services),
) -> dict[str, Any]:
    """Email a reset link to the address, if an active account uses it.

    The answer is the same whether or not one does, and the email goes out after the
    response, so neither its content nor its timing says which addresses have accounts.
    """
    with svc.db.transaction() as s:
        cfg = email.load(s, svc.secret_key)
    if cfg is None:
        raise BadRequest(
            "Password reset by email is not set up here. Ask a workspace admin for a link."
        )
    try:
        with svc.db.transaction() as s:
            issued = svc.auth.request_reset(s, body.email, ip=client_ip(request))
    except PrismError:  # an invalid address or too many requests: the same for any address
        raise
    except Exception:  # only an account's link writes to the database: don't let that show
        log.exception("Password reset request failed")
        issued = None
    if issued is not None:
        tasks.add_task(
            _send_reset, cfg, issued, account_mail.link(svc.settings.base_url, issued.token)
        )
    return {"ok": True, "expires_in_hours": SELF_RESET_HOURS}


@router.get("/invites/{token}")
def get_invite(token: str, svc: Services = Depends(services)) -> dict[str, Any]:
    from server.db.models import Workspace

    with svc.db.transaction() as s:
        inv = svc.auth.get_invite(s, token)
        ws = s.get(Workspace, inv.workspace_id)
        return {
            "email": inv.email,
            "role": inv.role,
            "kind": inv.kind,
            "workspace": ws.name if ws else "",
            "expires_at": inv.expires_at,
        }


@router.post("/invites/{token}/accept")
def accept_invite(
    token: str,
    body: AcceptIn,
    request: Request,
    response: Response,
    svc: Services = Depends(services),
) -> dict[str, Any]:
    from sqlalchemy import select

    from server.db.models import User
    from server.services.licensing import require_feature, seat_count

    with svc.db.transaction() as s:
        inv = svc.auth.get_invite(s, token)
        exists = s.scalars(select(User).where(User.email == inv.email)).first()
        if inv.kind == "invite" and exists is None:
            require_feature(svc, s, "users", current=seat_count(s))
        user = svc.auth.accept_invite(s, token, name=body.name, password=body.password)
        # The link proved who this is: sign in without the failed-password limit, which may
        # be what sent them to reset it.
        issued = svc.auth.start_session(
            s, user, ip=client_ip(request), user_agent=request.headers.get("user-agent")
        )
    svc.auth.limiter.reset(f"acct:{user.email}")
    _set_cookie(response, svc, issued.token)
    return {"ok": True, "user": user_out(user)}
