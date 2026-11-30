"""The database server's certificate and host name are checked (a local TLS server; no database).

`tests/data/test-*.pem` are a throwaway certificate authority and a server certificate for
`db.internal`, made only for these tests and valid for a century; the key protects nothing.
"""

import socket
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Thread

import pytest

from app.adapters.outbound.db.connection import RDS_CA_BUNDLE, tls_context

DATA = Path(__file__).parent / "data"
TEST_CA = DATA / "test-ca.pem"


@contextmanager
def tls_server() -> Iterator[int]:
    """Answers TLS handshakes with the test certificate for `db.internal`, until closed."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(DATA / "test-server.pem", DATA / "test-server.key")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()

    def serve() -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            try:
                with context.wrap_socket(connection, server_side=True):
                    pass
            except (ssl.SSLError, OSError):
                pass  # the client refused the certificate

    Thread(target=serve, daemon=True).start()
    try:
        yield listener.getsockname()[1]
    finally:
        listener.close()


def handshake(context: ssl.SSLContext, port: int, host_name: str) -> None:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname=host_name):
            pass


def test_the_bundled_rds_authorities_are_loaded_and_checks_are_on() -> None:
    context = tls_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert len(context.get_ca_certs()) > 50
    assert RDS_CA_BUNDLE.is_file()


def test_a_server_with_the_right_certificate_and_name_is_accepted() -> None:
    with tls_server() as port:
        handshake(tls_context(TEST_CA), port, "db.internal")


def test_a_server_answering_to_another_name_is_refused() -> None:
    with tls_server() as port, pytest.raises(ssl.SSLCertVerificationError):
        handshake(tls_context(TEST_CA), port, "elsewhere.internal")


def test_a_server_whose_certificate_the_bundle_does_not_vouch_for_is_refused() -> None:
    with tls_server() as port, pytest.raises(ssl.SSLCertVerificationError):
        handshake(tls_context(), port, "db.internal")
