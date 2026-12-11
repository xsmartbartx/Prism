"""Invitation and password reset messages: wording, links and escaping."""

from __future__ import annotations

from datetime import UTC, datetime

from server.services import account_mail, email

CFG = email.SmtpSettings(host="smtp.example.com", port=587, security="starttls", username="",
                         password="", sender="no-reply@acme.test", sender_name="Prism")
URL = "https://prism.acme.test/invite/abc?x=1&y=2"


def _parts(msg: object) -> tuple[str, str]:
    return (msg.get_body(("plain",)).get_content(),  # type: ignore[attr-defined]
            msg.get_body(("html",)).get_content())  # type: ignore[attr-defined]


def test_link() -> None:
    assert account_mail.link("https://prism.acme.test/", "tok") == "https://prism.acme.test/invite/tok"


def test_reset_asked_for() -> None:
    msg = account_mail.reset_message(CFG, "bea@acme.test", URL, hours=1)
    text, html = _parts(msg)
    assert msg["Subject"] == "Reset your Prism password" and msg["To"] == "bea@acme.test"
    assert URL in text and "expires in 1 hour." in text and "If it was not you" in text
    assert 'href="https://prism.acme.test/invite/abc?x=1&amp;y=2"' in html


def test_reset_sent_by_admin_is_escaped() -> None:
    msg = account_mail.reset_message(CFG, "bea@acme.test", URL, hours=24, by="<b>Ada</b>")
    text, html = _parts(msg)
    assert msg["Subject"] == "<b>Ada</b> sent you a link to reset your Prism password"
    assert "expires in 24 hours." in text and "<b>Ada</b> sent you a link" in text
    assert "&lt;b&gt;Ada&lt;/b&gt;" in html and "<b>Ada</b>" not in html


def test_invite() -> None:
    msg = account_mail.invite_message(CFG, "cy@acme.test", URL, inviter="Ada", workspace="R&D",
                                      role="author", expires=datetime(2026, 12, 14, tzinfo=UTC))
    text, html = _parts(msg)
    assert msg["Subject"] == "Ada invited you to R&D on Prism"
    assert "as author" in text and "expires on 14 December 2026" in text
    assert "<strong>R&amp;D</strong>" in html


def test_try_send_reports_instead_of_raising(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    build = lambda cfg: account_mail.reset_message(cfg, "bea@acme.test", URL, hours=1)  # noqa: E731
    assert account_mail.try_send(lambda: None, build) == {"emailed": False}

    def refuse(cfg: email.SmtpSettings, msg: object) -> None:
        raise email.EmailError("The mail server refused the recipient address")

    monkeypatch.setattr(email, "send", refuse)
    assert account_mail.try_send(lambda: CFG, build) == {
        "emailed": False, "email_error": "The mail server refused the recipient address"}

    def crash(cfg: email.SmtpSettings, msg: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(email, "send", crash)
    assert account_mail.try_send(lambda: CFG, build)["email_error"] == "The email could not be sent"
    monkeypatch.setattr(email, "send", lambda cfg, msg: None)
    assert account_mail.try_send(lambda: CFG, build) == {"emailed": True}
