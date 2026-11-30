"""Reading the database login from Secrets Manager (a fake client; no AWS, no database)."""

import json
import logging
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from app.adapters.outbound.aws import DatabaseLoginReader, DatabaseSecretError
from app.settings import Settings

SECRET_ARN = "arn:aws:secretsmanager:ca-central-1:123456789012:secret:rds!db-abc"
PASSWORD = "p@ss/w:rd#1?x"  # characters that must be escaped inside a URL


class FakeSecrets:
    def __init__(self, answer: Mapping[str, object] | Exception) -> None:
        self.answer = answer
        self.asked: list[str] = []

    def get_secret_value(self, *, SecretId: str) -> Mapping[str, object]:
        self.asked.append(SecretId)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def secret_value(**content: object) -> dict[str, object]:
    return {"SecretString": json.dumps(content)}


def aws_settings(host: str | None = "db.internal", name: str | None = "feedback") -> Settings:
    return Settings(
        database_secret_arn=SECRET_ARN,
        database_host=host,
        database_port=5433,
        database_name=name,
        # Set, but ignored when a secret is named: its password must never appear.
        database_url="postgresql+asyncpg://app:from-the-url@localhost/app",
    )


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({}, id="no SecretString (binary or empty)"),
        pytest.param({"SecretString": "not json {"}, id="not JSON"),
        pytest.param({"SecretString": json.dumps(["u", "p"])}, id="JSON but not an object"),
        pytest.param(secret_value(password="p"), id="no username"),
        pytest.param(secret_value(username="u"), id="no password"),
        pytest.param(secret_value(username="", password="p"), id="empty username"),
        pytest.param(secret_value(username="u", password=""), id="empty password"),
        pytest.param(secret_value(username="u", password=12345), id="password not text"),
    ],
)
def test_a_malformed_secret_fails_without_echoing_it(answer: Mapping[str, object]) -> None:
    with pytest.raises(DatabaseSecretError) as caught:
        DatabaseLoginReader(FakeSecrets(answer)).read(SECRET_ARN)
    assert "12345" not in str(caught.value)
    assert "not json" not in str(caught.value)
    assert caught.value.__cause__ is None


def test_an_empty_secret_name_fails_and_does_not_fall_back_to_the_database_url() -> None:
    with pytest.raises(DatabaseSecretError, match="empty"):
        DatabaseLoginReader(FakeSecrets(RuntimeError("must not be called"))).read("")


def test_no_region_fails_with_the_adapters_own_error(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION", "AWS_PROFILE", "AWS_CONFIG_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", "/nonexistent")
    with pytest.raises(DatabaseSecretError, match="NoRegionError"):
        DatabaseLoginReader().read(SECRET_ARN)


def client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "arn and details"}}, "GetSecretValue")


@pytest.mark.parametrize("code", ["ResourceNotFoundException", "AccessDeniedException"])
def test_a_missing_or_forbidden_secret_fails_with_the_aws_code(code: str) -> None:
    with pytest.raises(DatabaseSecretError, match=code) as caught:
        DatabaseLoginReader(FakeSecrets(client_error(code))).read(SECRET_ARN)
    assert "arn and details" not in str(caught.value)
    assert caught.value.__cause__ is None


def test_no_connection_to_aws_fails() -> None:
    error = EndpointConnectionError(endpoint_url="https://secretsmanager.example")
    with pytest.raises(DatabaseSecretError, match="EndpointConnectionError"):
        DatabaseLoginReader(FakeSecrets(error)).read(SECRET_ARN)


def test_a_debug_log_level_does_not_put_the_password_in_the_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A real boto3 client against a local stand-in for Secrets Manager, with the root logger at
    DEBUG as `APP_LOG_LEVEL=DEBUG` sets it: botocore must not log the response body."""
    body = json.dumps({"SecretString": json.dumps({"username": "dbadmin", "password": PASSWORD})})

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            payload = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/x-amz-json-1.1")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("AWS_ENDPOINT_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ca-central-1")
    saved = {n: logging.getLogger(n).level for n in ("", "boto3", "botocore", "urllib3")}
    try:
        logging.getLogger().setLevel(logging.DEBUG)
        with caplog.at_level(logging.DEBUG):
            login = DatabaseLoginReader().read(SECRET_ARN)
    finally:
        server.shutdown()
        server.server_close()
        for name, level in saved.items():
            logging.getLogger(name).setLevel(level)
    assert login.password == PASSWORD  # the stand-in was really asked
    assert PASSWORD not in caplog.text
    assert "SecretString" not in caplog.text


def test_a_child_logger_set_to_debug_on_its_own_is_pinned_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`botocore.parsers` logs response bodies; setting it to DEBUG must not bring them back."""
    child = logging.getLogger("botocore.parsers")
    saved = {n: logging.getLogger(n).level for n in ("botocore", "botocore.parsers")}
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ca-central-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://127.0.0.1:9")  # nothing answers: read fails
    try:
        child.setLevel(logging.DEBUG)
        with pytest.raises(DatabaseSecretError):
            DatabaseLoginReader().read(SECRET_ARN)
        assert child.getEffectiveLevel() >= logging.INFO
    finally:
        for name, level in saved.items():
            logging.getLogger(name).setLevel(level)
