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
import threading
import time
from collections.abc import Callable, Mapping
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
_log = logging.getLogger(__name__)


def _quiet_aws_loggers() -> None:
    """Raise those libraries' loggers, and every child of them that exists (`botocore.parsers`,
    which logs the response body, could have been set to DEBUG on its own), to INFO."""
    for name in list(logging.root.manager.loggerDict):
        if name.split(".")[0] in _QUIET_LOGGERS:
            logger = logging.getLogger(name)
            if logger.level != logging.NOTSET and logger.level < logging.INFO:
                logger.setLevel(logging.INFO)
    for name in _QUIET_LOGGERS:
        logger = logging.getLogger(name)
        if logger.getEffectiveLevel() < logging.INFO:
            logger.setLevel(logging.INFO)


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
                _quiet_aws_loggers()
                client = boto3.client("secretsmanager", config=_CLIENT_CONFIG)
                # Creating a client registers more child loggers.
                _quiet_aws_loggers()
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


class RotatingDatabaseLogin:
    """The database login for a process that outlives a password rotation.

    Reads the secret when built (so a start that cannot read it fails, as before) and keeps the
    login; `refresh` reads it again. RDS rotates the master user's secret on a schedule, and a
    warm web process then has the old password. A refresh that finds nothing new, or fails, is not
    repeated for `retry_after` seconds, so a database that refuses a password the secret really
    holds does not turn every connection attempt into a call to Secrets Manager."""

    def __init__(
        self,
        reader: DatabaseLoginReader,
        secret_id: str,
        *,
        retry_after: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._reader = reader
        self._secret_id = secret_id
        self._retry_after = retry_after
        self._clock = clock
        self._lock = threading.Lock()
        self._unchanged_at: float | None = None
        self._login = reader.read(secret_id)

    def current(self) -> DatabaseLogin:
        return self._login

    def refresh(self) -> DatabaseLogin:
        """The login read again; the one in use when that is unchanged or was just checked.
        Raises `DatabaseSecretError` when the secret cannot be read."""
        with self._lock:
            now = self._clock()
            if self._unchanged_at is not None and now - self._unchanged_at < self._retry_after:
                return self._login
            # A failed read backs off too, so a database that keeps refusing while Secrets
            # Manager is down does not turn every request into a call to it.
            self._unchanged_at = now
            fresh = self._reader.read(self._secret_id)
            if fresh != self._login:
                self._login = fresh
                self._unchanged_at = None
            return self._login
