"""Sign-in with a NEXORA account.

The NEXORA account app (account.onenexora.com/sso/prism) sends a signed-in NEXORA user here with a
two-minute, one-time HS256 token: their NEXORA user id, verified email and name, for audience
"prism". Prism accounts are made by workspace admins, so this never creates one: it signs in the
active account with that email (linking it to the NEXORA account the first time) or says to ask
an admin. Password sign-in stays as the break-glass way in.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DBSession

from core.clock import utcnow
from server.db.models import NexoraSignIn, User
from server.errors import Forbidden, Unauthorized
from server.services import audit

AUDIENCE = "prism"
MAX_LIFETIME = 600  # seconds; the account app issues two-minute links
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def enabled(secret: str | None) -> bool:
    return bool(secret) and len(secret or "") >= 32


def _b64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def verify(token: str, secret: str | None, *, now: float | None = None) -> dict[str, Any]:
    """The claims of a valid link: signature, audience, lifetime and shape are checked."""
    if not enabled(secret):
        raise Forbidden("NEXORA sign-in is not set up", code="nexora_off")
    invalid = Unauthorized("This NEXORA sign-in link is not valid", code="nexora_link_invalid")
    try:
        head, body, signature = token.split(".")
        if json.loads(_b64(head)).get("alg") != "HS256":
            raise invalid
        expected = hmac.new(str(secret).encode(), f"{head}.{body}".encode(), hashlib.sha256)
        if not hmac.compare_digest(expected.digest(), _b64(signature)):
            raise invalid
        claims = json.loads(_b64(body))
    except (ValueError, TypeError, AttributeError) as exc:
        raise invalid from exc
    if not isinstance(claims, dict):
        raise invalid
    at = time.time() if now is None else now
    exp = claims.get("exp")
    if not isinstance(exp, int) or exp <= at or exp - at > MAX_LIFETIME:
        raise invalid
    if claims.get("aud") != AUDIENCE:
        raise invalid
    sub, email, jti = claims.get("sub"), claims.get("email"), claims.get("jti")
    if not (isinstance(sub, str) and 0 < len(sub) <= 64):
        raise invalid
    if not (isinstance(jti, str) and 8 <= len(jti) <= 100):
        raise invalid
    if not (isinstance(email, str) and len(email) <= 320 and _EMAIL.match(email)):
        raise invalid
    return claims


def _use_once(s: DBSession, claims: dict[str, Any]) -> None:
    s.execute(delete(NexoraSignIn).where(NexoraSignIn.expires_at < utcnow()))
    if s.get(NexoraSignIn, claims["jti"]) is not None:
        raise Unauthorized("This NEXORA sign-in link was already used", code="nexora_link_invalid")
    s.add(NexoraSignIn(jti=claims["jti"], expires_at=datetime.fromtimestamp(claims["exp"], UTC)))
    s.flush()  # the primary key settles a race between two uses of one link


def account_for(s: DBSession, token: str, secret: str | None) -> User:
    """The active Prism account this link signs in, linked to the NEXORA account."""
    claims = verify(token, secret)
    _use_once(s, claims)
    nexora_id, email = claims["sub"], claims["email"].strip().lower()
    user = s.scalars(select(User).where(User.nexora_user_id == nexora_id)).first()
    if user is None:
        user = s.scalars(select(User).where(User.email == email)).first()
        if user is None:
            raise Forbidden("No Prism account uses this email", code="nexora_no_account")
        if user.nexora_user_id is not None:
            raise Forbidden("Linked to another NEXORA account", code="nexora_other_account")
        user.nexora_user_id = nexora_id
        audit.record(
            s,
            None,
            "auth.nexora_linked",
            target_type="user",
            target_id=user.id,
            description=f"{user.email} linked their NEXORA account",
        )
    if not user.is_active:
        raise Forbidden("This account is deactivated", code="account_deactivated")
    return user
