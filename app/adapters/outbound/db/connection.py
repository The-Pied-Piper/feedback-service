"""Connecting to the database over verified TLS with a login that can change while running.

Everything here is about one new connection; `engine.py` builds the engine that calls it."""

from __future__ import annotations

import asyncio
import logging
import ssl
from pathlib import Path
from typing import Protocol

import asyncpg

# Amazon's certificate authority bundle for RDS (every region); see the README for where it came
# from, its checksum and how to refresh it.
RDS_CA_BUNDLE = Path(__file__).with_name("rds-global-bundle.pem")

_log = logging.getLogger(__name__)


class Login(Protocol):
    @property
    def username(self) -> str: ...

    @property
    def password(self) -> str: ...


class LoginSource(Protocol):
    """Where the database login comes from when it can change while the service runs (the
    secret RDS rotates). `current` is the login in use; `refresh` reads it again and returns
    the new one, or the same one when nothing changed."""

    def current(self) -> Login: ...

    def refresh(self) -> Login: ...


def tls_context(ca_bundle: Path = RDS_CA_BUNDLE) -> ssl.SSLContext:
    """Trusts only the given certificate authorities and checks the server's host name. (asyncpg's
    own `ssl=require` checks neither, so whoever answered at the address would get the password.)"""
    context = ssl.create_default_context(cafile=str(ca_bundle))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


async def connect_with_rotation(
    login: LoginSource, host: str, port: int, database: str, context: ssl.SSLContext
) -> asyncpg.Connection:
    """A new connection; a refused password is read again once, so a process that was started
    before the secret rotated keeps working without a restart."""
    current = login.current()
    try:
        return await _connect(current, host, port, database, context)
    except asyncpg.InvalidPasswordError as refused:
        fresh = await _refreshed(login)
        if fresh is None or fresh.password == current.password:
            raise refused from None
        _log.info("The database password changed in the secret; connecting with the new one")
        return await _connect(fresh, host, port, database, context)


async def _connect(
    login: Login, host: str, port: int, database: str, context: ssl.SSLContext
) -> asyncpg.Connection:
    return await asyncpg.connect(
        user=login.username,
        password=login.password,
        host=host,
        port=port,
        database=database,
        ssl=context,
    )


async def _refreshed(login: LoginSource) -> Login | None:
    """The login read again, off the event loop; None (logged) when it cannot be read."""
    try:
        return await asyncio.to_thread(login.refresh)
    except Exception as error:  # whatever the source raises; only its type is logged
        _log.warning(
            "The database password was refused and could not be read again (%s)",
            type(error).__name__,
        )
        return None
