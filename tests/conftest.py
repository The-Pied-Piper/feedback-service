from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.testclient import TestClient

from app.adapters.outbound.db import Base, create_engine
from app.main import create_app
from app.settings import Settings


@pytest.fixture
def client() -> TestClient:
    test_client: TestClient = create_app(Settings()).test_client()
    return test_client


@pytest.fixture
async def isolated() -> AsyncIterator[AsyncEngine]:
    """Every table in a schema made for this test and dropped after it, so a test that deletes or
    lists never touches real rows in the dev database. Skipped when no database is reachable."""
    schema = f"test_{uuid4().hex}"
    base = create_engine(Settings())
    try:
        async with base.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    except OSError:
        await base.dispose()
        pytest.skip("no database reachable")
    engine = base.execution_options(schema_translate_map={None: schema})
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield engine
    async with base.begin() as connection:
        await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    await base.dispose()
