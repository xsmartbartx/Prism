"""Email delivery: settings checked and sealed, servers vetted, failures in words."""

from __future__ import annotations

import smtplib
import socket
from typing import Any

import pytest

from data.connectors.link import LinkError
from server.services import email
from server.services.email import EmailError, SmtpSettings, message, send

CFG = SmtpSettings(host="smtp.example.com", port=587, security="starttls", username="u",
                   password="p", sender="reports@example.com", sender_name="Prism")


class FakeSMTP:
    def __init__(self, fail: Exception | None = None) -> None:
        self.fail, self.sent, self.logins = fail, [], []

    def login(self, user: str, password: str) -> None:
        self.logins.append((user, password))
        if isinstance(self.fail, smtplib.SMTPAuthenticationError):
            raise self.fail

    def send_message(self, msg: Any) -> None:
        if self.fail and not isinstance(self.fail, smtplib.SMTPAuthenticationError):
            raise self.fail
        self.sent.append(msg)

    def quit(self) -> None:
        pass


def public(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


def test_sends_through_the_checked_address() -> None:
    fake, seen = FakeSMTP(), []

    def connect(cfg: SmtpSettings, address: str) -> Any:
        seen.append(address)
        return fake

    send(CFG, message(CFG, ["a@b.example"], "Hi", "Text", "<p>Html</p>"), resolver=public, connect=connect)
    assert seen == ["93.184.216.34"] and fake.logins == [("u", "p")]
    msg = fake.sent[0]
    assert msg["From"] == "Prism <reports@example.com>" and msg["To"] == "a@b.example"
    assert msg.get_body(("plain",)).get_content().strip() == "Text"
    assert "<p>Html</p>" in msg.get_body(("html",)).get_content()


@pytest.mark.parametrize(
    ("addresses", "allowed"),
    [(["10.1.2.3"], True), (["192.168.1.9"], True), (["127.0.0.1"], False),
     (["169.254.169.254"], False), (["fd00:ec2::254"], False), (["93.184.216.34", "127.0.0.1"], False)],
)
def test_server_addresses(addresses: list[str], allowed: bool) -> None:
    call = lambda: send(CFG, message(CFG, ["a@b.example"], "Hi", "x"),  # noqa: E731
                        resolver=lambda h, p: addresses, connect=lambda c, a: FakeSMTP())
    if allowed:
        call()
    else:
        with pytest.raises(EmailError, match="cannot be used"):
            call()


@pytest.mark.parametrize(
    ("error", "words"),
    [(smtplib.SMTPAuthenticationError(535, b"no"), "user name or password"),
     (smtplib.SMTPRecipientsRefused({}), "recipient"),
     (ConnectionRefusedError(61, "Connection refused"), "Could not connect to smtp.example.com:587"),
     (TimeoutError(), "did not answer in time")],
)
def test_failures_in_words(error: Exception, words: str) -> None:
    def connect(cfg: SmtpSettings, address: str) -> Any:
        if isinstance(error, OSError):
            raise error
        return FakeSMTP(error)

    with pytest.raises(EmailError, match=words):
        send(CFG, message(CFG, ["a@b.example"], "Hi", "x"), resolver=public, connect=connect)


def test_headers_cannot_be_injected() -> None:
    with pytest.raises(EmailError, match="invalid header"):
        message(CFG, ["a@b.example"], "Hi\nBcc: x@evil.example", "x")


def test_pinned_connections_use_the_checked_address(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def fake_create_connection(address: Any, *a: Any, **kw: Any) -> socket.socket:
        seen.append(address)
        raise ConnectionRefusedError(61, "Connection refused")

    monkeypatch.setattr(email.socket, "create_connection", fake_create_connection)
    with pytest.raises(OSError):
        email._PinnedSMTP("10.9.8.7", host="smtp.example.com", port=587, timeout=1)
    assert seen == [("10.9.8.7", 587)]  # never the name, which could resolve elsewhere by now


def test_a_name_that_does_not_resolve() -> None:
    def resolver(host: str, port: int) -> list[str]:
        raise LinkError(f"Could not find the server {host}")

    with pytest.raises(EmailError, match="could not be found"):
        send(CFG, message(CFG, ["a@b.example"], "Hi", "x"), resolver=resolver,
             connect=lambda c, a: FakeSMTP())


class FakeSession:
    def __init__(self) -> None:
        self.rows: dict[str, Any] = {}

    def get(self, model: Any, key: str) -> Any:
        return self.rows.get(key)

    def add(self, row: Any) -> None:
        self.rows[row.key] = row

    def delete(self, row: Any) -> None:
        self.rows.pop(row.key, None)


def test_settings_are_checked_and_the_password_sealed() -> None:
    s, key = FakeSession(), "k" * 32
    good = {"host": "smtp.example.com", "port": 465, "security": "ssl", "username": "u",
            "password": "secret", "sender": "reports@example.com", "sender_name": "Reports"}
    out = email.save_settings(s, good, key)  # type: ignore[arg-type]
    assert out["configured"] and out["has_password"] and "password" not in out
    assert s.rows["smtp"].value["password"] != "secret"  # sealed at rest
    assert email.load(s, key).password == "secret"  # type: ignore[arg-type, union-attr]
    email.save_settings(s, {**good, "password": None}, key)  # type: ignore[arg-type]
    assert email.load(s, key).password == "secret"  # type: ignore[arg-type, union-attr]  # kept
    email.save_settings(s, {**good, "password": ""}, key)  # type: ignore[arg-type]
    assert email.load(s, key).password == ""  # type: ignore[arg-type, union-attr]  # removed
    for bad, words in (({"host": "smtp://x"}, "host name"), ({"port": 0}, "between 1"),
                       ({"security": "tls13"}, "Security"), ({"sender": "nobody"}, "sent from"),
                       ({"sender_name": "A\nBcc: x"}, "not valid")):
        with pytest.raises(EmailError, match=words):
            email.save_settings(s, {**good, **bad}, key)  # type: ignore[arg-type]
    email.save_settings(s, good, key)  # type: ignore[arg-type]
    with pytest.raises(EmailError, match="can no longer be read"):  # the instance key changed
        email.load(s, "z" * 32)  # type: ignore[arg-type]
    email.clear_settings(s)  # type: ignore[arg-type]
    assert email.load(s, key) is None  # type: ignore[arg-type]
