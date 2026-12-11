"""Identity: passwords, sessions, API keys, invitations, first-run setup.

* Passwords: scrypt (stdlib), per-user salt, constant-time verify.
* Sessions: random 256-bit token in an HttpOnly cookie; only its SHA-256
  is stored, so a database leak does not leak live sessions.
* API keys: ``prism_<prefix>_<secret>``; shown once, stored hashed.
* Invites / password resets: single-use links, hashed, expiring — no
  SMTP server required; an admin copies the link to the person. With mail
  set up, people can also ask for a reset link themselves (``request_reset``).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session as DBSession

from core.clock import utcnow
from server.db.models import (
    ApiKey,
    Invite,
    Membership,
    Role,
    Session,
    User,
    Workspace,
)
from server.errors import BadRequest, Conflict, NotFound, TooManyRequests, Unauthorized
from server.services import audit
from server.services.context import Actor

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
MIN_PASSWORD = 10
SELF_RESET_HOURS = 1  # a link someone asked for by email
RESET_KINDS = ("reset", "self_reset")  # an admin's reset link, or one asked for
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        # Burn comparable time so absent accounts are not distinguishable.
        hashlib.scrypt(b"x", salt=b"0" * 16, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
        return False
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(digest) // 2,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk.hex(), digest)


def check_password_policy(password: str, email: str = "") -> None:
    if len(password) < MIN_PASSWORD:
        raise BadRequest(f"Password must be at least {MIN_PASSWORD} characters")
    if len(password) > 256:
        raise BadRequest("Password is too long")
    if email and password.lower() == email.lower():
        raise BadRequest("Password must not equal your email address")
    if len(set(password)) < 4:
        raise BadRequest("Password is too simple")


def normalize_email(email: str) -> str:
    e = email.strip().lower()
    if not _EMAIL.match(e) or len(e) > 320:
        raise BadRequest("Enter a valid email address")
    return e


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:60] or "workspace"


class LoginLimiter:
    """Sliding-window failed-login limiter, per client IP and per account."""

    def __init__(
        self,
        limit: int,
        window_s: int = 900,
        message: str = "Too many failed sign-in attempts; try again later",
    ) -> None:
        self.limit = limit
        self.window = window_s
        self.message = message
        self._fails: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._fails[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def check(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            for k in keys:
                if len(self._prune(k, now)) >= self.limit:
                    raise TooManyRequests(self.message)

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            for k in keys:
                self._prune(k, now).append(now)

    def admit(self, *keys: str) -> None:
        """Check and count one attempt under one lock: for requests counted whether or not
        they succeed, so concurrent ones cannot all pass the check before any is counted."""
        now = time.monotonic()
        with self._lock:
            queues = [self._prune(k, now) for k in keys]
            if any(len(q) >= self.limit for q in queues):
                raise TooManyRequests(self.message)
            for q in queues:
                q.append(now)

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)


@dataclass(frozen=True)
class IssuedSession:
    token: str
    session: Session


@dataclass(frozen=True)
class IssuedReset:
    """A password reset link someone asked for, to email to them."""

    token: str
    email: str


def _drop_resets(s: DBSession, email: str, *, keep: str | None = None) -> None:
    """Void the unused reset links for an address (once its password is set)."""
    q = delete(Invite).where(
        Invite.email == email, Invite.accepted_at.is_(None), Invite.kind.in_(RESET_KINDS)
    )
    if keep:
        q = q.where(Invite.id != keep)
    s.execute(q)


@dataclass(frozen=True)
class IssuedSecret:
    """A plaintext secret shown to the user exactly once."""

    secret: str
    record_id: str


class AuthService:
    def __init__(self, session_hours: int, login_limit: int) -> None:
        self.session_hours = session_hours
        self.limiter = LoginLimiter(login_limit)
        # Per address and per client: enough to retry a lost email, too few to flood an inbox.
        self.reset_limiter = LoginLimiter(
            5, 3600, "Too many password reset requests; try again later"
        )

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    @staticmethod
    def needs_setup(s: DBSession) -> bool:
        return (s.scalar(select(func.count()).select_from(User)) or 0) == 0

    def setup(
        self, s: DBSession, *, email: str, name: str, password: str, workspace_name: str
    ) -> tuple[User, Workspace]:
        if not self.needs_setup(s):
            raise Conflict("This instance is already set up")
        email = normalize_email(email)
        check_password_policy(password, email)
        user = User(
            email=email,
            name=name.strip() or email,
            password_hash=hash_password(password),
            is_superadmin=True,
        )
        ws = Workspace(name=workspace_name.strip() or "My workspace", slug=slugify(workspace_name))
        s.add_all([user, ws])
        s.flush()
        s.add(Membership(user_id=user.id, workspace_id=ws.id, role=Role.ADMIN.value))
        s.flush()
        actor = Actor(user.id, user.email, ws.id, Role.ADMIN)
        audit.record(
            s,
            actor,
            "instance.setup",
            target_type="workspace",
            target_id=ws.id,
            description=f"Instance set up by {email}",
        )
        return user, ws

    # ------------------------------------------------------------------
    # Sessions
    # ------------------------------------------------------------------

    def login(
        self, s: DBSession, email: str, password: str, *, ip: str | None, user_agent: str | None
    ) -> IssuedSession:
        key_ip, key_acct = f"ip:{ip}", f"acct:{email.strip().lower()}"
        self.limiter.check(key_ip, key_acct)
        user = s.scalars(select(User).where(User.email == email.strip().lower())).first()
        if not verify_password(password, user.password_hash if user else None) or not (
            user and user.is_active
        ):
            self.limiter.fail(key_ip, key_acct)
            audit.record(
                s,
                None,
                "auth.login_failed",
                target_type="user",
                target_id=user.id if user else None,
                description=f"Failed sign-in for {email.strip().lower()[:200]}",
                details={"ip": ip},
            )
            raise Unauthorized("Incorrect email or password")
        self.limiter.reset(key_acct)
        return self.start_session(s, user, ip=ip, user_agent=user_agent)

    def start_session(
        self, s: DBSession, user: User, *, ip: str | None, user_agent: str | None
    ) -> IssuedSession:
        """Sign in an account whose identity is already proven (a password, or a link)."""
        token = secrets.token_urlsafe(32)
        sess = Session(
            id=sha256(token),
            user_id=user.id,
            expires_at=utcnow() + timedelta(hours=self.session_hours),
            ip=ip,
            user_agent=(user_agent or "")[:400],
        )
        user.last_login_at = utcnow()
        s.add(sess)
        s.flush()
        audit.record(
            s,
            None,
            "auth.login",
            target_type="user",
            target_id=user.id,
            description=f"{user.email} signed in",
            details={"ip": ip},
        )
        return IssuedSession(token=token, session=sess)

    @staticmethod
    def resolve_session(s: DBSession, token: str) -> User | None:
        sess = s.get(Session, sha256(token))
        if sess is None or sess.expires_at <= utcnow():
            return None
        user = s.get(User, sess.user_id)
        if user is None or not user.is_active:
            return None
        return user

    @staticmethod
    def logout(s: DBSession, token: str) -> None:
        s.execute(delete(Session).where(Session.id == sha256(token)))

    @staticmethod
    def revoke_all_sessions(s: DBSession, user_id: str) -> None:
        s.execute(delete(Session).where(Session.user_id == user_id))

    @staticmethod
    def purge_expired(s: DBSession) -> int:
        res = s.execute(delete(Session).where(Session.expires_at <= utcnow()))
        return int(res.rowcount or 0)  # type: ignore[attr-defined]

    def change_password(
        self, s: DBSession, user: User, current: str, new: str, keep_token: str | None
    ) -> None:
        if not verify_password(current, user.password_hash):
            raise BadRequest("Current password is incorrect")
        self.set_password(s, user, new, keep_session=keep_token)
        audit.record(
            s,
            None,
            "auth.password_changed",
            target_type="user",
            target_id=user.id,
            description=f"{user.email} changed their password",
        )

    @staticmethod
    def set_password(
        s: DBSession,
        user: User,
        password: str,
        *,
        reactivate: bool = False,
        keep_session: str | None = None,
        keep_link: str | None = None,
    ) -> None:
        """Set a password; whatever worked with the old one stops working.

        Signs the account out everywhere but ``keep_session`` and voids its other reset
        links, so a link asked for earlier cannot replace the password chosen now."""
        check_password_policy(password, user.email)
        user.password_hash = hash_password(password)
        if reactivate:
            user.is_active = True
        q = delete(Session).where(Session.user_id == user.id)
        if keep_session:
            q = q.where(Session.id != sha256(keep_session))
        s.execute(q)
        _drop_resets(s, user.email, keep=keep_link)

    # ------------------------------------------------------------------
    # API keys
    # ------------------------------------------------------------------

    @staticmethod
    def create_api_key(s: DBSession, actor: Actor, name: str) -> IssuedSecret:
        if not actor.user_id:
            raise BadRequest("API keys belong to users")
        prefix = secrets.token_hex(4)
        secret = f"prism_{prefix}_{secrets.token_urlsafe(32)}"
        key = ApiKey(
            user_id=actor.user_id,
            workspace_id=actor.workspace_id,
            name=name.strip()[:200] or "API key",
            prefix=prefix,
            key_hash=sha256(secret),
        )
        s.add(key)
        s.flush()
        audit.record(
            s,
            actor,
            "apikey.create",
            target_type="api_key",
            target_id=key.id,
            description=f"Created API key '{key.name}'",
        )
        return IssuedSecret(secret=secret, record_id=key.id)

    @staticmethod
    def resolve_api_key(s: DBSession, secret: str) -> ApiKey | None:
        if not secret.startswith("prism_"):
            return None
        key = s.scalars(select(ApiKey).where(ApiKey.key_hash == sha256(secret))).first()
        if key is None or key.revoked_at is not None:
            return None
        key.last_used_at = utcnow()
        return key

    @staticmethod
    def revoke_api_key(s: DBSession, actor: Actor, key_id: str) -> None:
        key = s.get(ApiKey, key_id)
        if key is None or key.workspace_id != actor.workspace_id:
            raise NotFound("API key not found")
        if key.user_id != actor.user_id:
            actor.require("admin")
        key.revoked_at = utcnow()
        audit.record(
            s,
            actor,
            "apikey.revoke",
            target_type="api_key",
            target_id=key.id,
            description=f"Revoked API key '{key.name}'",
        )

    # ------------------------------------------------------------------
    # Invites and password resets
    # ------------------------------------------------------------------

    @staticmethod
    def create_invite(
        s: DBSession,
        actor: Actor,
        email: str,
        role: Role,
        *,
        kind: str = "invite",
        hours: int = 72,
    ) -> IssuedSecret:
        actor.require("admin")
        email = normalize_email(email)
        if kind == "invite":
            existing = s.scalars(select(User).where(User.email == email)).first()
            if existing and any(m.workspace_id == actor.workspace_id for m in existing.memberships):
                raise Conflict(f"{email} is already a member of this workspace")
        token = secrets.token_urlsafe(32)
        inv = Invite(
            token_hash=sha256(token),
            workspace_id=actor.workspace_id,
            email=email,
            role=role.value,
            created_by=actor.user_id,
            expires_at=utcnow() + timedelta(hours=hours),
            kind=kind,
        )
        s.add(inv)
        s.flush()
        audit.record(
            s,
            actor,
            f"{kind}.create",
            target_type="invite",
            target_id=inv.id,
            description=f"{'Invited' if kind == 'invite' else 'Reset link for'} {email}"
            + (f" as {role.value}" if kind == "invite" else ""),
        )
        return IssuedSecret(secret=token, record_id=inv.id)

    def request_reset(self, s: DBSession, email: str, *, ip: str | None) -> IssuedReset | None:
        """Start a password reset that someone asked for by email.

        Returns the link to email, or None when no active account uses the address. The
        caller answers the same either way, so the answer never says whether an account
        exists. A new link voids the one asked for before it; disabled accounts get none,
        since only an admin re-enables an account.
        """
        address = normalize_email(email)
        self.reset_limiter.admit(f"ip:{ip}", f"acct:{address}")
        # Locked, so concurrent requests for one account take turns and the later one voids
        # the earlier link (on PostgreSQL; SQLite runs one writer at a time anyway).
        user = s.scalars(select(User).where(User.email == address).with_for_update()).first()
        if user is None or not user.is_active or not user.memberships:
            return None
        home = min(user.memberships, key=lambda m: m.created_at)
        s.execute(
            delete(Invite).where(
                Invite.email == user.email,
                Invite.accepted_at.is_(None),
                Invite.kind == "self_reset",
            )
        )
        token = secrets.token_urlsafe(32)
        inv = Invite(
            token_hash=sha256(token),
            workspace_id=home.workspace_id,
            email=user.email,
            role=home.role,
            created_by=user.id,
            expires_at=utcnow() + timedelta(hours=SELF_RESET_HOURS),
            kind="self_reset",
        )
        s.add(inv)
        s.flush()
        audit.record(
            s,
            None,
            "self_reset.create",
            target_type="user",
            target_id=user.id,
            description=f"{user.email} asked for a password reset link",
            details={"ip": ip},
            workspace_id=home.workspace_id,
        )
        return IssuedReset(token=token, email=user.email)

    @staticmethod
    def get_invite(s: DBSession, token: str) -> Invite:
        inv = s.scalars(select(Invite).where(Invite.token_hash == sha256(token))).first()
        if inv is None or inv.accepted_at is not None or inv.expires_at <= utcnow():
            raise NotFound("This link is invalid or has expired")
        if inv.kind == "self_reset":
            user = s.scalars(select(User).where(User.email == inv.email)).first()
            if user is None or not user.is_active:  # disabled since it was asked for
                raise NotFound("This link is invalid or has expired")
        return inv

    def accept_invite(self, s: DBSession, token: str, *, name: str, password: str) -> User:
        inv = self.get_invite(s, token)
        check_password_policy(password, inv.email)
        # Claim the link in one conditional write, so two requests racing on it cannot both
        # use it (the second waits for the first, then matches nothing).
        claimed = s.execute(
            update(Invite)
            .where(Invite.id == inv.id, Invite.accepted_at.is_(None))
            .values(accepted_at=utcnow())
        )
        if claimed.rowcount != 1:  # type: ignore[attr-defined]
            raise NotFound("This link is invalid or has expired")
        user = s.scalars(select(User).where(User.email == inv.email)).first()
        if inv.kind in RESET_KINDS:
            if user is None:
                raise NotFound("Account not found")
            # An admin-issued reset link re-enables the account; one asked for never does.
            self.set_password(s, user, password, reactivate=inv.kind == "reset", keep_link=inv.id)
        else:
            if user is None:
                user = User(
                    email=inv.email,
                    name=name.strip() or inv.email,
                    password_hash=hash_password(password),
                )
                s.add(user)
                s.flush()
            elif not user.password_hash:
                user.password_hash = hash_password(password)
            already = s.scalars(
                select(Membership).where(
                    Membership.user_id == user.id, Membership.workspace_id == inv.workspace_id
                )
            ).first()
            if already is None:
                s.add(Membership(user_id=user.id, workspace_id=inv.workspace_id, role=inv.role))
        s.flush()
        actor = Actor(user.id, user.email, inv.workspace_id, Role(inv.role))
        what = "invitation" if inv.kind == "invite" else "password reset"
        audit.record(
            s,
            actor,
            f"{inv.kind}.accept",
            target_type="user",
            target_id=user.id,
            description=f"{user.email} accepted {what}",
        )
        return user
