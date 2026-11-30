"""The database login, read from AWS Secrets Manager.

The only module that imports the AWS library; an import-linter contract keeps it that way. Used by
the composition roots through `app.wiring` and by nothing else, so there is no port for it.

The secret is the one RDS keeps for the master user: a JSON object with `username` and `password`.
Where the database is (host, port, name) is not secret and comes from the settings. Whatever goes
wrong, the error names the setting and the AWS error code at most: never the secret's content, the
password or the connection string.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.engine import URL

from app.settings import Settings

# The database refuses a connection without TLS (the database module's rds.force_ssl). `require`
# also makes the app refuse to fall back to a plain one.
_QUERY = {"ssl": "require"}
# A start that cannot reach Secrets Manager should fail in seconds, not hang until the function's
# timeout.
_CLIENT_CONFIG = Config(
    connect_timeout=5, read_timeout=10, retries={"mode": "standard", "total_max_attempts": 3}
)
# At DEBUG these libraries log whole responses, and the response to GetSecretValue holds the
# password. The application's own log level (APP_LOG_LEVEL=DEBUG is common) must not reach them.
_QUIET_LOGGERS = ("boto3", "botocore", "urllib3")


class DatabaseSecretError(Exception):
    """The database login could not be read or is not usable; the message is safe to log."""


class SecretsClient(Protocol):
    """The one Secrets Manager call used (a boto3 client answers it)."""

    def get_secret_value(self, *, SecretId: str) -> Mapping[str, object]: ...


def _parse(text: str) -> object:
    try:
        return json.loads(text)
    except ValueError:
        pass
    # Raised outside the except block so no parse error, which holds the text, is chained.
    raise DatabaseSecretError("The database secret is not JSON")


def _read_login(client: SecretsClient | None, secret_id: str) -> tuple[str, str]:
    try:
        # Built here, inside the try: a missing region is an AWS configuration error too.
        if client is None:
            for name in _QUIET_LOGGERS:
                logging.getLogger(name).setLevel(logging.INFO)
            client = boto3.client("secretsmanager", config=_CLIENT_CONFIG)
        response = client.get_secret_value(SecretId=secret_id)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "unknown")
        raise DatabaseSecretError(
            f"Could not read the database secret named by APP_DATABASE_SECRET_ARN ({code})"
        ) from None
    except BotoCoreError as error:
        raise DatabaseSecretError(
            "Could not reach Secrets Manager to read the database secret "
            f"named by APP_DATABASE_SECRET_ARN ({type(error).__name__})"
        ) from None
    text = response.get("SecretString")
    if not isinstance(text, str):
        raise DatabaseSecretError("The database secret has no text value")
    content = _parse(text)
    if not isinstance(content, dict):
        raise DatabaseSecretError("The database secret is not a JSON object")
    username, password = content.get("username"), content.get("password")
    if not isinstance(username, str) or not username:
        raise DatabaseSecretError("The database secret has no username")
    if not isinstance(password, str) or not password:
        raise DatabaseSecretError("The database secret has no password")
    return username, password


class DatabaseUrlResolver:
    """Where the engine connects to: the secret's login on AWS, `APP_DATABASE_URL` otherwise.

    The Secrets Manager client is built on first use; tests hand in a fake.
    """

    def __init__(self, client: SecretsClient | None = None) -> None:
        self._client = client

    def resolve(self, settings: Settings) -> str | URL:
        """Without `APP_DATABASE_SECRET_ARN` (local development, tests) this is
        `APP_DATABASE_URL`, as before. With it, the login comes from the secret and the address
        from `APP_DATABASE_HOST`, `APP_DATABASE_PORT` and `APP_DATABASE_NAME`. Raises
        `DatabaseSecretError` when it cannot; it never falls back to `APP_DATABASE_URL` then.
        """
        secret_id = settings.database_secret_arn
        if secret_id is None:
            return settings.database_url
        if not secret_id:
            raise DatabaseSecretError("APP_DATABASE_SECRET_ARN is set but empty")
        if not settings.database_host or not settings.database_name:
            raise DatabaseSecretError(
                "APP_DATABASE_SECRET_ARN needs APP_DATABASE_HOST and APP_DATABASE_NAME as well"
            )
        username, password = _read_login(self._client, secret_id)
        return URL.create(
            "postgresql+asyncpg",
            username=username,
            password=password,
            host=settings.database_host,
            port=settings.database_port,
            database=settings.database_name,
            query=_QUERY,
        )
