"""Email against a real SMTP server on a local socket: STARTTLS and TLS with a certificate
checked for the host name, AUTH, and the message delivered."""

from __future__ import annotations

import base64
import datetime as dt
import socketserver
import ssl
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from server.services import email
from server.services.email import EmailError, SmtpSettings, message, send

HOST = "smtp.example.com"


def make_cert(tmp: Path) -> tuple[Path, Path]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = tmp / "cert.pem", tmp / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return cert_path, key_path


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, tls: ssl.SSLContext, implicit: bool) -> None:
        self.tls, self.implicit, self.got = tls, implicit, {"tls": False, "auth": None, "data": ""}
        super().__init__(("127.0.0.1", 0), Handler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass  # a client refusing the certificate ends the handshake; that is the test


class Handler(socketserver.BaseRequestHandler):
    server: Server

    def handle(self) -> None:
        conn = self.request
        if self.server.implicit:
            conn = self.server.tls.wrap_socket(conn, server_side=True)
            self.server.got["tls"] = True
        f = conn.makefile("rwb")

        def say(line: str) -> None:
            f.write(line.encode() + b"\r\n")
            f.flush()

        say(f"220 {HOST} ready")
        while line := f.readline().decode().strip():
            cmd = line.split(" ", 1)[0].upper()
            if cmd in ("EHLO", "HELO"):
                caps = [] if self.server.got["tls"] else ["STARTTLS"]
                for c in [HOST, *caps, "AUTH PLAIN"][:-1]:
                    say(f"250-{c}")
                say("250 AUTH PLAIN")
            elif cmd == "STARTTLS":
                say("220 go ahead")
                conn = self.server.tls.wrap_socket(conn, server_side=True)
                f = conn.makefile("rwb")
                self.server.got["tls"] = True
            elif cmd == "AUTH":
                self.server.got["auth"] = base64.b64decode(line.split()[2]).decode()
                say("235 accepted")
            elif cmd in ("MAIL", "RCPT"):
                say("250 ok")
            elif cmd == "DATA":
                say("354 go on")
                body = []
                while (part := f.readline().decode()) not in (".\r\n", ""):
                    body.append(part)
                self.server.got["data"] = "".join(body)
                say("250 queued")
            elif cmd == "QUIT":
                say("221 bye")
                return
            else:
                say("500 what")


@pytest.fixture
def smtp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    cert, key = make_cert(tmp_path)
    server_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    server_ctx.load_cert_chain(cert, key)
    original = ssl.create_default_context
    # Trust the test certificate; host name checking stays on.
    monkeypatch.setattr(email.ssl, "create_default_context", lambda *a, **k: original(cafile=str(cert)))
    # The test server listens on loopback, which real settings may never use.
    monkeypatch.setattr(email, "address_problem", lambda address, allow_private: None)
    servers: list[Server] = []

    def start(implicit: bool = False) -> Server:
        srv = Server(server_ctx, implicit)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv

    yield start
    for srv in servers:
        srv.shutdown()
        srv.server_close()


def cfg(srv: Server, **kw: Any) -> SmtpSettings:
    base = {"host": HOST, "port": srv.server_address[1], "security": "starttls", "username": "mailer",
            "password": "s3cret", "sender": "reports@example.com", "sender_name": "Prism"}
    return SmtpSettings(**{**base, **kw})


def deliver(c: SmtpSettings) -> None:
    send(c, message(c, ["bea@example.com"], "Hello", "Body text"), resolver=lambda h, p: ["127.0.0.1"])


def test_starttls_checks_the_certificate_for_the_host_name(smtp: Any) -> None:
    srv = smtp()
    deliver(cfg(srv))
    assert srv.got["tls"] and srv.got["auth"] == "\0mailer\0s3cret"
    assert "Subject: Hello" in srv.got["data"] and "Body text" in srv.got["data"]


def test_implicit_tls(smtp: Any) -> None:
    srv = smtp(implicit=True)
    deliver(cfg(srv, security="ssl"))
    assert srv.got["tls"] and "Subject: Hello" in srv.got["data"]


def test_a_certificate_for_another_name_is_refused(smtp: Any) -> None:
    srv = smtp()
    with pytest.raises(EmailError, match=r"secure connection to other\.example\.com failed"):
        deliver(cfg(srv, host="other.example.com"))
    assert srv.got["data"] == ""


def test_credentials_smtp_cannot_encode(smtp: Any) -> None:
    srv = smtp()
    with pytest.raises(EmailError, match="cannot accept"):
        deliver(cfg(srv, password="pässword"))
