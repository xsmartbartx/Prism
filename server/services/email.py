"""Email delivery over SMTP: the instance's mail settings, a test message, and sending.

The instance owner enters an SMTP server (an email provider's, or the organisation's relay)
in Settings. The password is sealed with the instance secret key like other credentials.
Until a server is set, nothing is emailed and the app works as before (invitation links are
copied by hand).

The server's address is checked before connecting, as link imports are: loopback,
link-local (cloud metadata) and multicast addresses are refused, while private networks are
allowed (an internal mail relay is normal for a self-hosted install). The connection is
pinned to the checked address, and TLS still verifies the certificate for the host name.
"""

from __future__ import annotations

import contextlib
import re
import smtplib
import socket
import ssl
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Any

from sqlalchemy.orm import Session

from core.errors import PrismError
from data.connectors.link import LinkError, address_problem, system_resolver
from server.db.models import Setting
from server.services.secrets import SecretUnavailable, seal, unseal

KEY = "smtp"
SECURITY = ("starttls", "ssl", "none")
TIMEOUT = 20  # seconds, for connecting and for each SMTP exchange
_HOST = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*$"
)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

Resolver = Callable[[str, int], list[str]]


class EmailError(PrismError):
    """Mail could not be sent, or the mail settings are not valid."""


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    security: str
    username: str
    password: str
    sender: str
    sender_name: str


def _stored(s: Session) -> dict[str, Any]:
    row = s.get(Setting, KEY)
    return dict(row.value) if row is not None else {}


def public_settings(s: Session) -> dict[str, Any]:
    """The mail settings without the password: what Settings shows."""
    v = _stored(s)
    return {
        "configured": bool(v.get("host")),
        "host": v.get("host", ""),
        "port": v.get("port", 587),
        "security": v.get("security", "starttls"),
        "username": v.get("username", ""),
        "sender": v.get("sender", ""),
        "sender_name": v.get("sender_name", "Prism"),
        "has_password": bool(v.get("password")),
    }


def is_configured(s: Session) -> bool:
    return bool(_stored(s).get("host"))


def save_settings(s: Session, data: dict[str, Any], secret_key: str) -> dict[str, Any]:
    """Check and store mail settings. A password of None keeps the stored one; "" clears it."""
    host = str(data.get("host") or "").strip().rstrip(".")
    if not _HOST.match(host):
        raise EmailError("Enter the mail server's host name, such as smtp.example.com")
    try:
        port = int(data.get("port") or 0)
    except (TypeError, ValueError) as exc:
        raise EmailError("The port must be a number") from exc
    if not 1 <= port <= 65535:
        raise EmailError("The port must be between 1 and 65535")
    security = str(data.get("security") or "starttls")
    if security not in SECURITY:
        raise EmailError("Security must be STARTTLS, SSL/TLS or none")
    sender = str(data.get("sender") or "").strip()
    if not _EMAIL.match(sender) or len(sender) > 254:
        raise EmailError("Enter the address mail is sent from, such as reports@example.com")
    name = str(data.get("sender_name") or "Prism").strip()
    username = str(data.get("username") or "").strip()
    if any(ch in name + username for ch in "\r\n") or len(name) > 80 or len(username) > 254:
        raise EmailError("The sender name or user name is not valid")
    current = _stored(s)
    password = data.get("password")
    sealed = (
        current.get("password", "")
        if password is None
        else (seal(str(password), secret_key) if password else "")
    )
    value = {
        "host": host,
        "port": port,
        "security": security,
        "username": username,
        "password": sealed,
        "sender": sender,
        "sender_name": name,
    }
    row = s.get(Setting, KEY)
    if row is None:
        s.add(Setting(key=KEY, value=value))
    else:
        row.value = value
    return public_settings(s) | {"configured": True, "has_password": bool(sealed)}


def clear_settings(s: Session) -> None:
    row = s.get(Setting, KEY)
    if row is not None:
        s.delete(row)


def load(s: Session, secret_key: str) -> SmtpSettings | None:
    v = _stored(s)
    if not v.get("host"):
        return None
    try:
        password = unseal(v["password"], secret_key) if v.get("password") else ""
    except SecretUnavailable as exc:
        raise EmailError(
            "The stored mail password can no longer be read (the server's secret key changed); "
            "enter it again under Settings → Email"
        ) from exc
    return SmtpSettings(
        host=v["host"],
        port=int(v["port"]),
        security=v["security"],
        username=v.get("username", ""),
        password=password,
        sender=v["sender"],
        sender_name=v.get("sender_name", "Prism"),
    )


def _address(host: str, port: int, resolver: Resolver) -> str:
    """The one address to connect to: every address the name resolves to must be allowed."""
    try:
        addresses = resolver(host, port)
    except (OSError, LinkError) as exc:
        raise EmailError(f"The mail server {host} could not be found") from exc
    if not addresses:
        raise EmailError(f"The mail server {host} could not be found")
    for address in addresses:
        problem = address_problem(address, allow_private=True)
        if problem:
            raise EmailError(f"The mail server {host} resolves to {problem}; it cannot be used")
    return addresses[0]


class _PinnedSMTP(smtplib.SMTP):
    """SMTP to a checked address; the host name stays for EHLO and STARTTLS verification."""

    def __init__(self, address: str, **kw: Any) -> None:
        self._address = address
        super().__init__(**kw)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return socket.create_connection((self._address, port), timeout, self.source_address)


class _PinnedSMTPSSL(smtplib.SMTP_SSL):
    """Implicit TLS to a checked address, verifying the certificate for the host name."""

    def __init__(self, address: str, **kw: Any) -> None:
        self._address = address
        super().__init__(**kw)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        raw = socket.create_connection((self._address, port), timeout, self.source_address)
        return self.context.wrap_socket(raw, server_hostname=host)


def _connect(cfg: SmtpSettings, address: str) -> smtplib.SMTP:
    """Connect to the checked address. The host name goes to the constructor, which keeps it
    (``_host``) for EHLO and for verifying the certificate in STARTTLS or implicit TLS:
    calling connect() later would leave it empty and STARTTLS would fail."""
    context = ssl.create_default_context()
    if cfg.security == "ssl":
        return _PinnedSMTPSSL(
            address, host=cfg.host, port=cfg.port, context=context, timeout=TIMEOUT
        )
    smtp = _PinnedSMTP(address, host=cfg.host, port=cfg.port, timeout=TIMEOUT)
    if cfg.security == "starttls":
        smtp.starttls(context=context)
    return smtp


def message(
    cfg: SmtpSettings,
    to: list[str],
    subject: str,
    text: str,
    html: str | None = None,
    *,
    attachments: Sequence[tuple[str, bytes, str]] = (),
) -> EmailMessage:
    """A message from the configured sender (header values with line breaks are refused).

    ``attachments`` are (file name, content, MIME type) triples."""
    msg = EmailMessage()
    try:
        msg["From"] = formataddr((cfg.sender_name, cfg.sender))
        msg["To"] = ", ".join(to)
        msg["Subject"] = subject
    except ValueError as exc:
        raise EmailError("The message has an invalid header") from exc
    msg["Message-ID"] = make_msgid(domain=cfg.sender.rsplit("@", 1)[-1])
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    for filename, content, mime in attachments:
        maintype, _, subtype = mime.partition("/")
        msg.add_attachment(content, maintype=maintype, subtype=subtype, filename=filename)
    return msg


def send(
    cfg: SmtpSettings,
    msg: EmailMessage,
    *,
    resolver: Resolver = system_resolver,
    connect: Callable[[SmtpSettings, str], smtplib.SMTP] = _connect,
) -> None:
    """Deliver one message, or raise EmailError saying why not (in words a person can act on)."""
    address = _address(cfg.host, cfg.port, resolver)
    try:
        smtp = connect(cfg, address)
        try:
            if cfg.username:
                smtp.login(cfg.username, cfg.password)
            smtp.send_message(msg)
        finally:
            with contextlib.suppress(smtplib.SMTPException, OSError):
                smtp.quit()
    except UnicodeError as exc:
        raise EmailError(
            "The user name or password has characters the mail server cannot accept"
        ) from exc
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailError("The mail server refused the user name or password") from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise EmailError("The mail server refused the recipient address") from exc
    except smtplib.SMTPSenderRefused as exc:
        raise EmailError(f"The mail server refused the sender address {cfg.sender}") from exc
    except smtplib.SMTPNotSupportedError as exc:
        raise EmailError("The mail server does not support STARTTLS; try SSL/TLS") from exc
    except ssl.SSLError as exc:
        raise EmailError(f"A secure connection to {cfg.host} failed ({exc.reason or exc})") from exc
    except TimeoutError as exc:
        raise EmailError(f"The mail server {cfg.host} did not answer in time") from exc
    except smtplib.SMTPException as exc:
        raise EmailError(f"The mail server answered with an error: {exc}") from exc
    except OSError as exc:
        raise EmailError(
            f"Could not connect to {cfg.host}:{cfg.port} ({exc.strerror or exc})"
        ) from exc
