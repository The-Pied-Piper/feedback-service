"""`build_wiring` and the database login: the secret on AWS, `APP_DATABASE_URL` otherwise."""

import pytest

from app.adapters.outbound.aws import DatabaseSecretError
from app.settings import Settings
from app.wiring import build_wiring
from tests.test_database_secret import (
    PASSWORD,
    SECRET_ARN,
    FakeSecrets,
    aws_settings,
    client_error,
    secret_value,
)


async def test_without_a_secret_name_the_database_url_is_used_and_aws_is_not_asked() -> None:
    fake = FakeSecrets(RuntimeError("must not be called"))
    wiring = build_wiring(Settings(database_url="postgresql+asyncpg://u:p@elsewhere:5/db"), fake)
    try:
        assert wiring.engine.url.host == "elsewhere"
        assert fake.asked == []
    finally:
        await wiring.dispose()


async def test_build_wiring_connects_with_the_secrets_login() -> None:
    fake = FakeSecrets(secret_value(username="dbadmin", password=PASSWORD))
    wiring = build_wiring(aws_settings(), fake)
    try:
        assert fake.asked == [SECRET_ARN]
        assert wiring.engine.url.username == "dbadmin"
        assert wiring.engine.url.password is None
        assert PASSWORD not in repr(wiring.engine.url)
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


def test_an_empty_secret_name_fails_and_never_falls_back_to_the_database_url() -> None:
    settings = Settings(database_secret_arn="", database_url="postgresql+asyncpg://u:p@x/db")
    with pytest.raises(DatabaseSecretError, match="empty"):
        build_wiring(settings, FakeSecrets(RuntimeError("must not be called")))
