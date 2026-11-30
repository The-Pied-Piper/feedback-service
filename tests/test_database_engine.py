"""The database engine built from a login read from the secret (no AWS, no database)."""

import pytest
from sqlalchemy.engine import URL

from app.adapters.outbound.aws import DatabaseLoginReader, RotatingDatabaseLogin
from app.adapters.outbound.db import create_engine
from app.settings import Settings
from tests.test_database_secret import (
    PASSWORD,
    SECRET_ARN,
    FakeSecrets,
    aws_settings,
    secret_value,
)


class StaticLogin:
    """A login that never changes."""

    def __init__(self, username: str, password: str) -> None:
        self.username = username
        self.password = password

    def current(self) -> "StaticLogin":
        return self

    def refresh(self) -> "StaticLogin":
        return self


def engine_url(fake: FakeSecrets, settings: Settings | None = None) -> URL:
    """What `build_wiring` does with a secret name, without the session factory."""
    settings = settings or aws_settings()
    assert settings.database_secret_arn is not None
    login = RotatingDatabaseLogin(DatabaseLoginReader(fake), settings.database_secret_arn)
    return create_engine(settings, login=login).url


def test_the_login_comes_from_the_secret_and_the_address_from_the_settings() -> None:
    fake = FakeSecrets(secret_value(username="dbadmin", password=PASSWORD))
    url = engine_url(fake)
    assert fake.asked == [SECRET_ARN]
    assert url.drivername == "postgresql+asyncpg"
    # The password is not in the URL: it is handed to the driver on each new connection.
    assert (url.username, url.password) == ("dbadmin", None)
    assert (url.host, url.port, url.database) == ("db.internal", 5433, "feedback")
    assert url.query == {}


def test_an_extra_field_in_the_secret_is_ignored() -> None:
    fake = FakeSecrets(secret_value(username="u", password="p", host="x", dbname="y"))
    url = engine_url(fake)
    assert url.host == "db.internal"
    assert url.database == "feedback"


@pytest.mark.parametrize(
    "settings",
    [aws_settings(host=None), aws_settings(name=None), aws_settings(host="")],
    ids=["no host", "no name", "empty host"],
)
def test_a_secret_name_without_the_address_fails(settings: Settings) -> None:
    with pytest.raises(ValueError, match="APP_DATABASE_HOST"):
        create_engine(settings, login=StaticLogin("u", "p"))


def test_the_password_is_hidden_in_the_text_form_and_the_repr() -> None:
    fake = FakeSecrets(secret_value(username="dbadmin", password=PASSWORD))
    url = engine_url(fake)
    assert PASSWORD not in repr(url)
    assert PASSWORD not in url.render_as_string()
    assert PASSWORD not in repr(aws_settings())
    assert PASSWORD not in repr(DatabaseLoginReader(fake).read(SECRET_ARN))


@pytest.mark.parametrize(
    "host", ["/var/run/postgresql", "/tmp", "db.example.com,/tmp", "a.example.com,b.example.com"]
)
def test_a_socket_path_or_host_list_is_refused_because_it_could_skip_tls(host: str) -> None:
    with pytest.raises(ValueError, match="one host name"):
        create_engine(aws_settings(host=host), login=StaticLogin("u", "p"))
