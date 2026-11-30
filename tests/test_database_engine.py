"""The database engine built from a login read from the secret (no AWS, no database)."""

import pytest
from sqlalchemy.engine import URL

from app.adapters.outbound.aws import DatabaseLoginReader
from app.adapters.outbound.db import create_engine
from app.settings import Settings
from tests.test_database_secret import (
    PASSWORD,
    SECRET_ARN,
    FakeSecrets,
    aws_settings,
    secret_value,
)


def engine_url(fake: FakeSecrets, settings: Settings | None = None) -> URL:
    """What `build_wiring` does with a secret name, without the session factory."""
    settings = settings or aws_settings()
    assert settings.database_secret_arn is not None
    login = DatabaseLoginReader(fake).read(settings.database_secret_arn)
    return create_engine(settings, username=login.username, password=login.password).url


def test_the_login_comes_from_the_secret_and_the_address_from_the_settings() -> None:
    fake = FakeSecrets(secret_value(username="dbadmin", password=PASSWORD))
    url = engine_url(fake)
    assert fake.asked == [SECRET_ARN]
    assert url.drivername == "postgresql+asyncpg"
    assert (url.username, url.password) == ("dbadmin", PASSWORD)
    assert (url.host, url.port, url.database) == ("db.internal", 5433, "feedback")
    # TLS is required, so the app never falls back to a plain connection.
    assert url.query == {"ssl": "require"}


def test_an_extra_field_in_the_secret_is_ignored() -> None:
    fake = FakeSecrets(secret_value(username="u", password="p", host="x", dbname="y"))
    url = engine_url(fake)
    assert url.host == "db.internal"
    assert url.database == "feedback"


def test_the_dialect_turns_the_tls_query_into_the_driver_setting() -> None:
    engine = create_engine(aws_settings(), username="u", password="p")
    _, kwargs = engine.dialect.create_connect_args(engine.url)
    assert kwargs["ssl"] == "require"
    assert kwargs["host"] == "db.internal"


@pytest.mark.parametrize(
    "settings",
    [aws_settings(host=None), aws_settings(name=None), aws_settings(host="")],
    ids=["no host", "no name", "empty host"],
)
def test_a_secret_name_without_the_address_fails(settings: Settings) -> None:
    with pytest.raises(ValueError, match="APP_DATABASE_HOST"):
        create_engine(settings, username="u", password="p")


def test_the_password_is_hidden_in_the_text_form_and_the_repr() -> None:
    fake = FakeSecrets(secret_value(username="dbadmin", password=PASSWORD))
    url = engine_url(fake)
    assert PASSWORD not in repr(url)
    assert PASSWORD not in url.render_as_string()
    assert PASSWORD not in repr(aws_settings())
    assert PASSWORD not in repr(DatabaseLoginReader(fake).read(SECRET_ARN))


def test_a_login_with_only_one_half_fails_instead_of_using_the_database_url() -> None:
    with pytest.raises(ValueError, match="both"):
        create_engine(aws_settings(), username="u")
    with pytest.raises(ValueError, match="both"):
        create_engine(aws_settings(), password="p")
