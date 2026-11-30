"""A password rotated after the process started: read again on a refusal, once (no database)."""

import json
import logging

import asyncpg
import pytest

from app.adapters.outbound.aws import (
    DatabaseLoginReader,
    DatabaseSecretError,
    RotatingDatabaseLogin,
)
from app.adapters.outbound.db import connection as engine_module
from app.adapters.outbound.db.connection import Login, connect_with_rotation, tls_context
from tests.test_database_secret import SECRET_ARN, FakeSecrets, client_error, secret_value


class Rotating(FakeSecrets):
    """A secret that answers with the next password in the list each time it is read."""

    def __init__(self, *passwords: str) -> None:
        super().__init__(secret_value(username="dbadmin", password=passwords[0]))
        self.passwords = list(passwords)

    def get_secret_value(self, *, SecretId: str) -> dict[str, object]:
        self.asked.append(SecretId)
        password = self.passwords.pop(0) if len(self.passwords) > 1 else self.passwords[0]
        return {"SecretString": json.dumps({"username": "dbadmin", "password": password})}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def login_for(fake: FakeSecrets, clock: Clock | None = None) -> RotatingDatabaseLogin:
    return RotatingDatabaseLogin(DatabaseLoginReader(fake), SECRET_ARN, clock=clock or Clock())


def test_the_secret_is_read_when_built_and_not_again_until_refreshed() -> None:
    fake = Rotating("old")
    login = login_for(fake)
    assert login.current().password == "old"
    assert login.current().password == "old"
    assert len(fake.asked) == 1


def test_a_refresh_picks_up_the_new_password() -> None:
    login = login_for(Rotating("old", "new"))
    assert login.refresh().password == "new"
    assert login.current().password == "new"


def test_a_refresh_that_finds_nothing_new_is_not_repeated_for_a_while() -> None:
    fake, clock = Rotating("same"), Clock()
    login = login_for(fake, clock)
    assert login.refresh().password == "same"
    assert login.refresh().password == "same"
    assert len(fake.asked) == 2  # built, then one refresh; the second refresh was skipped
    clock.now += 31
    login.refresh()
    assert len(fake.asked) == 3


def test_a_rotation_right_after_an_unchanged_check_is_still_picked_up_later() -> None:
    fake, clock = Rotating("old", "old", "new"), Clock()
    login = login_for(fake, clock)
    assert login.refresh().password == "old"
    clock.now += 31
    assert login.refresh().password == "new"


class Connector:
    """Stands in for `asyncpg.connect`: only the accepted password gets a connection."""

    def __init__(self, accepted: str) -> None:
        self.accepted = accepted
        self.tried: list[str] = []

    async def __call__(
        self, login: Login, host: str, port: int, database: str, context: object
    ) -> str:
        password = login.password
        self.tried.append(password)
        if password != self.accepted:
            raise asyncpg.InvalidPasswordError("password authentication failed")
        return "connection"


async def new_connection(
    monkeypatch: pytest.MonkeyPatch, fake: FakeSecrets, connector: Connector
) -> object:
    monkeypatch.setattr(engine_module, "_connect", connector)
    return await connect_with_rotation(
        login_for(fake), "db.internal", 5432, "feedback", tls_context()
    )


async def test_a_refused_password_is_read_again_and_the_new_one_is_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = Connector(accepted="new")
    result = await new_connection(monkeypatch, Rotating("old", "new"), connector)
    assert result == "connection"
    assert connector.tried == ["old", "new"]


async def test_a_password_the_secret_still_holds_is_refused_without_a_second_try(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = Connector(accepted="something else")
    with pytest.raises(asyncpg.InvalidPasswordError):
        await new_connection(monkeypatch, Rotating("same"), connector)
    assert connector.tried == ["same"]


async def test_a_secret_that_cannot_be_read_again_leaves_the_original_refusal(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class Then(FakeSecrets):
        def get_secret_value(self, *, SecretId: str) -> dict[str, object]:
            if self.asked:
                raise client_error("ThrottlingException")
            self.asked.append(SecretId)
            return secret_value(username="dbadmin", password="old")

    connector = Connector(accepted="new")
    with caplog.at_level(logging.WARNING), pytest.raises(asyncpg.InvalidPasswordError):
        await new_connection(monkeypatch, Then({}), connector)
    assert "DatabaseSecretError" in caplog.text
    assert connector.tried == ["old"]


def test_a_failed_refresh_is_not_repeated_for_a_while() -> None:
    class Then(FakeSecrets):
        def get_secret_value(self, *, SecretId: str) -> dict[str, object]:
            self.asked.append(SecretId)
            if len(self.asked) > 1:
                raise client_error("ThrottlingException")
            return secret_value(username="dbadmin", password="old")

    fake, clock = Then({}), Clock()
    login = login_for(fake, clock)
    with pytest.raises(DatabaseSecretError):
        login.refresh()
    assert login.refresh().password == "old"  # skipped, not read again
    assert len(fake.asked) == 2
