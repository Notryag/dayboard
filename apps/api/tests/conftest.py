from __future__ import annotations

# ruff: noqa: E402 -- test database safety must be configured before importing dayboard.db

import asyncio
import os
from uuid import UUID

import pytest
from sqlalchemy.engine import make_url

os.environ["DAYBOARD_RATE_LIMIT_ENABLED"] = "false"
os.environ["DAYBOARD_ENV"] = "local"
os.environ["DAYBOARD_AUTH_COOKIE_SECURE"] = "false"
test_database_url = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://dayboard:dayboard@127.0.0.1:5432/dayboard_test",
)
if not (make_url(test_database_url).database or "").endswith("_test"):
    raise RuntimeError("TEST_DATABASE_URL must use a database name ending in _test")
os.environ["DATABASE_URL"] = test_database_url


from dayboard.domain.identity import UserContext

pytest_plugins = ["dayboard_test_fixtures"]


@pytest.fixture
def user_context() -> UserContext:
    return UserContext(
        user_id=UUID("00000000-0000-0000-0000-000000000002"),
        timezone="Asia/Shanghai",
        locale="zh-CN",
    )


def pytest_collection_modifyitems(items):
    for item in items:
        marker = (
            "postgres"
            if ("db_session" in item.fixturenames or item.get_closest_marker("postgres"))
            else "unit"
        )
        item.add_marker(getattr(pytest.mark, marker))


def pytest_asyncio_loop_factories():
    # psycopg's async PostgreSQL driver needs a selector loop on Windows.
    factory = asyncio.SelectorEventLoop if os.name == "nt" else asyncio.new_event_loop
    return {"default": factory}
