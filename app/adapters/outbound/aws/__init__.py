"""Outbound adapters for AWS services. The AWS library is imported only in this package."""

from app.adapters.outbound.aws.database_secret import (
    DatabaseLogin,
    DatabaseLoginReader,
    DatabaseSecretError,
    RotatingDatabaseLogin,
    SecretsClient,
)

__all__ = [
    "DatabaseLogin",
    "DatabaseLoginReader",
    "DatabaseSecretError",
    "RotatingDatabaseLogin",
    "SecretsClient",
]
