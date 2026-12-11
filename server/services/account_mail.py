"""Account emails: invitations and password reset links.

Each is sent only when mail is set up; the link itself always works without it,
so callers keep showing it to copy when sending is off or fails.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from datetime import datetime
from email.message import EmailMessage
from typing import Any

from server.services import email

log = logging.getLogger(__name__)


def link(base_url: str, token: str) -> str:
    """The page that accepts an invitation or sets a new password."""
    return f"{base_url.rstrip('/')}/invite/{token}"


def _hours(n: int) -> str:
    return "1 hour" if n == 1 else f"{n} hours"


def invite_message(
    cfg: email.SmtpSettings,
    to: str,
    url: str,
    *,
    inviter: str,
    workspace: str,
    role: str,
    expires: datetime | None,
) -> EmailMessage:
    when = f"{expires.day} {expires:%B %Y}" if expires else ""
    text = (
        f"{inviter} invited you to join {workspace} on Prism as {role}.\n\n"
        f"Accept the invitation: {url}\n\n"
        + (f"The link works once and expires on {when}.\n" if when else "")
        + "If you did not expect this, you can ignore this message.\n"
    )
    h = html.escape
    page = (
        f"<p>{h(inviter)} invited you to join <strong>{h(workspace)}</strong>"
        f" on Prism as {h(role)}.</p>"
        f'<p><a href="{h(url, quote=True)}">Accept the invitation</a></p>'
        + (f"<p>The link works once and expires on {h(when)}.</p>" if when else "")
        + "<p>If you did not expect this, you can ignore this message.</p>"
    )
    return email.message(cfg, [to], f"{inviter} invited you to {workspace} on Prism", text, page)


def reset_message(
    cfg: email.SmtpSettings, to: str, url: str, *, hours: int, by: str | None = None
) -> EmailMessage:
    """A reset link someone asked for (``by`` None), or one an admin sent them."""
    if by:
        subject = f"{by} sent you a link to reset your Prism password"
        opening = f"{by} sent you a link to choose a new password for your Prism account ({to})."
        ignore = "If you did not expect this, ask them about it; your password stays as it is."
    else:
        subject = "Reset your Prism password"
        opening = f"Someone asked to reset the password of your Prism account ({to})."
        ignore = "If it was not you, ignore this message: your password stays as it is."
    rules = (
        f"The link works once and expires in {_hours(hours)}. "
        "Setting a password signs you out everywhere else."
    )
    text = f"{opening}\n\nChoose a new password: {url}\n\n{rules}\n{ignore}\n"
    h = html.escape
    page = (
        f"<p>{h(opening)}</p>"
        f'<p><a href="{h(url, quote=True)}">Choose a new password</a></p>'
        f"<p>{h(rules)}</p><p>{h(ignore)}</p>"
    )
    return email.message(cfg, [to], subject, text, page)


def try_send(
    load: Callable[[], email.SmtpSettings | None],
    build: Callable[[email.SmtpSettings], EmailMessage],
) -> dict[str, Any]:
    """Send if mail is set up, and say what happened instead of raising.

    The link the message carries is already saved, so a failure here must not lose it:
    the caller returns it to copy, with the reason.
    """
    try:
        cfg = load()
        if cfg is None:
            return {"emailed": False}
        email.send(cfg, build(cfg))
    except email.EmailError as exc:
        return {"emailed": False, "email_error": str(exc)}
    except Exception:
        log.exception("Account email failed")
        return {"emailed": False, "email_error": "The email could not be sent"}
    return {"emailed": True}
