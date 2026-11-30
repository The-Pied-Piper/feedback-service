"""Reading the database login from Secrets Manager (a fake client; no AWS, no database)."""

import json
import logging
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from sqlalchemy.engine import URL

from app.adapters.outbound.aws import DatabaseSecretError, DatabaseUrlResolver
from app.adapters.outbound.db import create_engine
from app.settings import Settings
from app.wiring import build_wiring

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


def test_without_a_secret_name_the_database_url_is_used_and_aws_is_not_asked() -> None:
    settings = Settings(database_url="postgresql+asyncpg://u:p@elsewhere/db")
    fake = FakeSecrets(RuntimeError("must not be called"))
    assert DatabaseUrlResolver(fake).resolve(settings) == "postgresql+asyncpg://u:p@elsewhere/db"
    assert fake.asked == []


def test_the_login_comes_from_the_secret_and_the_address_from_the_settings() -> None:
    fake = FakeSecrets(secret_value(username="dbadmin", password=PASSWORD))
    url = DatabaseUrlResolver(fake).resolve(aws_settings())
    assert isinstance(url, URL)
    assert fake.asked == [SECRET_ARN]
    assert url.drivername == "postgresql+asyncpg"
    assert (url.username, url.password) == ("dbadmin", PASSWORD)
    assert (url.host, url.port, url.database) == ("db.internal", 5433, "feedback")
    # TLS is required, so the app never falls back to a plain connection.
    assert url.query == {"ssl": "require"}


def test_an_extra_field_in_the_secret_is_ignored() -> None:
    fake = FakeSecrets(secret_value(username="u", password="p", host="x", dbname="y"))
    url = DatabaseUrlResolver(fake).resolve(aws_settings())
    assert isinstance(url, URL)
    assert url.host == "db.internal"
    assert url.database == "feedback"


def test_the_dialect_turns_the_tls_query_into_the_driver_setting() -> None:
    fake = FakeSecrets(secret_value(username="u", password="p"))
    url = DatabaseUrlResolver(fake).resolve(aws_settings())
    assert isinstance(url, URL)
    engine = create_engine(aws_settings(), url)
    _, kwargs = engine.dialect.create_connect_args(engine.url)
    assert kwargs["ssl"] == "require"
    assert kwargs["host"] == "db.internal"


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
        DatabaseUrlResolver(FakeSecrets(answer)).resolve(aws_settings())
    assert "12345" not in str(caught.value)
    assert "not json" not in str(caught.value)
    assert caught.value.__cause__ is None


def test_an_empty_secret_name_fails_and_does_not_fall_back_to_the_database_url() -> None:
    settings = Settings(database_secret_arn="", database_url="postgresql+asyncpg://u:p@x/db")
    with pytest.raises(DatabaseSecretError, match="empty"):
        DatabaseUrlResolver(FakeSecrets(RuntimeError("must not be called"))).resolve(settings)


def test_no_region_fails_with_the_adapters_own_error(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION", "AWS_PROFILE", "AWS_CONFIG_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", "/nonexistent")
    with pytest.raises(DatabaseSecretError, match="NoRegionError"):
        DatabaseUrlResolver().resolve(aws_settings())


def client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "arn and details"}}, "GetSecretValue")


@pytest.mark.parametrize("code", ["ResourceNotFoundException", "AccessDeniedException"])
def test_a_missing_or_forbidden_secret_fails_with_the_aws_code(code: str) -> None:
    with pytest.raises(DatabaseSecretError, match=code) as caught:
        DatabaseUrlResolver(FakeSecrets(client_error(code))).resolve(aws_settings())
    assert "arn and details" not in str(caught.value)


def test_no_connection_to_aws_fails() -> None:
    error = EndpointConnectionError(endpoint_url="https://secretsmanager.example")
    with pytest.raises(DatabaseSecretError, match="EndpointConnectionError"):
        DatabaseUrlResolver(FakeSecrets(error)).resolve(aws_settings())


@pytest.mark.parametrize(
    "settings",
    [aws_settings(host=None), aws_settings(name=None), aws_settings(host="")],
    ids=["no host", "no name", "empty host"],
)
def test_a_secret_name_without_the_address_fails_before_asking_aws(settings: Settings) -> None:
    fake = FakeSecrets(RuntimeError("must not be called"))
    with pytest.raises(DatabaseSecretError, match="APP_DATABASE_HOST"):
        DatabaseUrlResolver(fake).resolve(settings)
    assert fake.asked == []


def test_the_password_is_hidden_in_the_text_form_and_the_repr() -> None:
    fake = FakeSecrets(secret_value(username="dbadmin", password=PASSWORD))
    url = DatabaseUrlResolver(fake).resolve(aws_settings())
    assert isinstance(url, URL)
    assert PASSWORD not in repr(url)
    assert PASSWORD not in url.render_as_string()
    assert PASSWORD not in repr(aws_settings())


async def test_build_wiring_connects_with_the_secrets_login() -> None:
    fake = FakeSecrets(secret_value(username="dbadmin", password=PASSWORD))
    wiring = build_wiring(aws_settings(), fake)
    try:
        assert fake.asked == [SECRET_ARN]
        assert wiring.engine.url.username == "dbadmin"
        assert wiring.engine.url.password == PASSWORD
        assert wiring.engine.url.host == "db.internal"
    finally:
        await wiring.dispose()


async def test_build_wiring_without_a_secret_name_uses_the_database_url() -> None:
    wiring = build_wiring(Settings(database_url="postgresql+asyncpg://u:p@elsewhere:5/db"))
    try:
        assert wiring.engine.url.host == "elsewhere"
    finally:
        await wiring.dispose()


async def test_build_wiring_fails_when_the_secret_cannot_be_read() -> None:
    with pytest.raises(DatabaseSecretError):
        build_wiring(aws_settings(), FakeSecrets(client_error("AccessDeniedException")))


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
    saved = {n: logging.getLogger(n).level for n in ("boto3", "botocore", "urllib3")}
    try:
        logging.getLogger().setLevel(logging.DEBUG)
        with caplog.at_level(logging.DEBUG):
            url = DatabaseUrlResolver().resolve(aws_settings())
    finally:
        server.shutdown()
        server.server_close()
        for name, level in saved.items():
            logging.getLogger(name).setLevel(level)
    assert isinstance(url, URL)
    assert url.password == PASSWORD  # the stand-in was really asked
    assert PASSWORD not in caplog.text
    assert "SecretString" not in caplog.text
