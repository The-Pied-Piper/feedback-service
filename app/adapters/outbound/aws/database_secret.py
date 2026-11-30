"""The database login, read from AWS Secrets Manager.

The only module that imports the AWS library; an import-linter contract keeps it that way. Used by
the composition roots through `app.wiring` and by nothing else, so there is no port for it.

The secret is the one RDS keeps for the master user: a JSON object with `username` and `password`.
This module only reads and checks the login; building the connection (address, driver, TLS) is
the database adapter's job and choosing the source is the composition root's. Whatever goes
wrong, the error names the setting and the AWS error code at most: never the secret's content, the
password or the connection string.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

# A start that cannot reach Secrets Manager should fail in seconds, not hang until the function's
# timeout.
_CLIENT_CONFIG = Config(
    connect_timeout=5, read_timeout=10, retries={"mode": "standard", "total_max_attempts": 3}
)
# At DEBUG these libraries log whole responses, and the response to GetSecretValue holds the
# password. The application's own log level (APP_LOG_LEVEL=DEBUG is common) must not reach them.
_QUIET_LOGGERS = ("boto3", "botocore", "urllib3")


@dataclass(frozen=True)
class DatabaseLogin:
    username: str
    password: str = field(repr=False)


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


class DatabaseLoginReader:
    """Reads the database login from the secret; the client is built on first use (tests hand in
    a fake). Raises `DatabaseSecretError` when it cannot."""

    def __init__(self, client: SecretsClient | None = None) -> None:
        self._client = client

    def read(self, secret_id: str) -> DatabaseLogin:
        if not secret_id:
            raise DatabaseSecretError("APP_DATABASE_SECRET_ARN is set but empty")
        try:
            # Built here, inside the try: a missing region is an AWS configuration error too.
            client = self._client
            if client is None:
                for name in _QUIET_LOGGERS:
                    logger = logging.getLogger(name)
                    if logger.getEffectiveLevel() < logging.INFO:
                        logger.setLevel(logging.INFO)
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
        return DatabaseLogin(username, password)
