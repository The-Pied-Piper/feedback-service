import re
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from the environment with the ``APP_`` prefix."""

    model_config = SettingsConfigDict(env_prefix="APP_", env_file=".env", extra="ignore")

    log_level: str = "INFO"
    validate_responses: bool = True
    database_url: str = "postgresql+asyncpg://app:app@localhost:5432/app"
    database_echo: bool = False
    # On AWS the login is read from this Secrets Manager secret (its ARN) and the address from the
    # three settings below; database_url is then unused. Unset (local development, tests), the
    # service connects with database_url. None of these holds the password.
    database_secret_arn: str | None = None
    database_host: str | None = None
    database_port: int = 5432
    database_name: str | None = None
    # Messages of every kind the service takes in an hour; above it answers 429.
    hourly_message_limit: int = 30
    # Largest request body taken, in bytes. The longest legal body is about 62 KB when every
    # character is escaped in JSON (\\uXXXX or a surrogate pair); unescaped it is about 25 KB.
    max_body_bytes: int = 73728
    # Website origins allowed to call the API from a browser, as a comma-separated list, e.g.
    # "https://aftertaxlens.com,http://localhost:5173". Empty means no cross-origin access.
    cors_allowed_origins: Annotated[list[str], NoDecode] = []

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        """The environment gives one comma-separated string; split it into items."""
        return value.split(",") if isinstance(value, str) else value

    @field_validator("cors_allowed_origins", mode="after")
    @classmethod
    def _check_origins(cls, value: list[str]) -> list[str]:
        """Normalise and check every origin, whatever its input shape; a typo fails at startup."""
        origins: list[str] = []
        for item in value:
            origin = _normalise_origin(item)
            if origin and origin not in origins:
                origins.append(origin)
        return origins


_LABEL = r"[a-z0-9]([a-z0-9-]*[a-z0-9])?"
_HOST = re.compile(rf"{_LABEL}(\.{_LABEL})*")
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _normalise_origin(raw: str) -> str:
    """`scheme://host[:port]` as a browser sends it (lower case, no default port); "" if blank."""
    text = raw.strip().rstrip("/").lower()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
        host, port = parts.hostname, parts.port
    except ValueError as error:
        raise ValueError(
            f"not an origin (want scheme://host[:port], no wildcard): {raw.strip()!r}"
        ) from error
    if (
        parts.scheme not in _DEFAULT_PORTS
        or host is None
        or not _HOST.fullmatch(host)
        or parts.netloc != host + (f":{port}" if port is not None else "")
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise ValueError(f"not an origin (want scheme://host[:port], no wildcard): {raw.strip()!r}")
    if port is None or port == _DEFAULT_PORTS[parts.scheme]:
        return f"{parts.scheme}://{host}"
    return f"{parts.scheme}://{host}:{port}"
