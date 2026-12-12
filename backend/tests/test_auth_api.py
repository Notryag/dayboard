from __future__ import annotations

from collections.abc import AsyncIterator
from hashlib import sha256
from uuid import UUID

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.config import Settings, get_settings
from app.db.session import get_session
from app.dependencies.resources import get_command_dispatcher
from app.main import app
from app.models.identity import UserRow


class RecordingDispatcher:
    def __init__(self) -> None:
        self.enqueued: list[UUID] = []
        self.cancelled: list[UUID] = []

    async def enqueue(self, run_id: UUID) -> None:
        self.enqueued.append(run_id)

    async def cancel(self, run_id: UUID) -> bool:
        self.cancelled.append(run_id)
        return True


async def test_register_login_logout_and_resolve_user_context(
    db_session: AsyncSession,
) -> None:
    settings = Settings(
        DAYBOARD_AUTH_MODE="password",
        DAYBOARD_RATE_LIMIT_ENABLED=False,
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            registered = await client.post(
                "/api/auth/register",
                json={
                    "username": "Alice.Test",
                    "password": "correct-horse-battery-staple",
                    "email": "ALICE@example.com",
                    "timezone": "America/New_York",
                },
            )
            assert registered.status_code == 201
            assert registered.json()["username"] == "alice.test"
            assert registered.json()["email"] == "alice@example.com"
            assert registered.json()["timezone"] == "Asia/Shanghai"
            token = registered.json()["access_token"]
            assert registered.headers["cache-control"] == "no-store"
            assert "set-cookie" not in registered.headers
            client.headers["Authorization"] = f"Bearer {token}"

            user = await db_session.scalar(
                select(UserRow).options(undefer(UserRow.password_hash), undefer(UserRow.token_hash))
            )
            assert user is not None
            assert user.password_hash != "correct-horse-battery-staple"
            assert user.token_hash == sha256(token.encode()).hexdigest()
            assert user.timezone == "Asia/Shanghai"

            me = await client.get("/api/auth/me")
            assert me.status_code == 200
            assert me.json()["timezone"] == "Asia/Shanghai"
            assert "access_token" not in me.json()
            owned_thread = await client.post("/api/threads", json={"title": "Private"})
            assert owned_thread.status_code == 201

            logged_out = await client.post("/api/auth/logout")
            assert logged_out.status_code == 204
            assert (await client.get("/api/auth/me")).status_code == 401
            del client.headers["Authorization"]

            rejected = await client.post(
                "/api/auth/login",
                json={"identifier": "alice.test", "password": "wrong"},
            )
            assert rejected.status_code == 401
            logged_in = await client.post(
                "/api/auth/login",
                json={
                    "identifier": "ALICE@EXAMPLE.COM",
                    "password": "correct-horse-battery-staple",
                },
            )
            assert logged_in.status_code == 200
            first = logged_in.json()["access_token"]
            assert first != token
            again = await client.post(
                "/api/auth/login",
                json={"identifier": "alice.test", "password": "correct-horse-battery-staple"},
            )
            assert again.status_code == 200
            client.headers["Authorization"] = f"Bearer {first}"
            assert (await client.get("/api/auth/me")).status_code == 401
            assert (await client.post("/api/auth/logout")).status_code == 204
            client.headers["Authorization"] = f"Bearer {again.json()['access_token']}"
            assert (await client.get("/api/auth/me")).status_code == 200
    finally:
        app.dependency_overrides.clear()


async def test_eval_bearer_token_resolves_only_configured_active_identity(
    db_session: AsyncSession,
) -> None:
    settings = Settings(
        DAYBOARD_AUTH_MODE="password",
        DAYBOARD_RATE_LIMIT_ENABLED=False,
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            registered = await client.post(
                "/api/auth/register",
                json={
                    "username": "eval-runner",
                    "password": "eval-runner-password",
                },
            )
            assert registered.status_code == 201
            identity = registered.json()
            raw_token = "dayboard-eval-test-token"
            settings = Settings(
                DAYBOARD_AUTH_MODE="password",
                DAYBOARD_RATE_LIMIT_ENABLED=False,
                DAYBOARD_EVAL_AUTH_TOKEN_SHA256=sha256(raw_token.encode()).hexdigest(),
                DAYBOARD_EVAL_USER_ID=identity["user_id"],
            )

            me = await client.get(
                "/api/auth/me",
                headers={"Authorization": f"Bearer {raw_token}"},
            )
            thread = await client.post(
                "/api/threads",
                json={"title": "Eval isolation"},
                headers={"Authorization": f"Bearer {raw_token}"},
            )
            rejected = await client.get(
                "/api/auth/me",
                headers={"Authorization": "Bearer wrong-token"},
            )

        assert me.status_code == 200
        assert me.json()["username"] == "eval-runner"
        assert thread.status_code == 201
        assert rejected.status_code == 401
        assert rejected.json()["error"]["code"] == "INVALID_EVAL_TOKEN"
    finally:
        app.dependency_overrides.clear()


async def test_request_id_is_returned_and_invalid_input_is_replaced() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        accepted = await client.get("/openapi.json", headers={"X-Request-ID": "support-123"})
        generated = await client.get("/openapi.json", headers={"X-Request-ID": "bad request id"})

    assert accepted.headers["x-request-id"] == "support-123"
    assert generated.headers["x-request-id"].startswith("req_")
    assert generated.headers["x-request-id"] != "bad request id"


async def test_password_sessions_cannot_read_another_users_thread(
    db_session: AsyncSession,
) -> None:
    settings = Settings(DAYBOARD_AUTH_MODE="password", DAYBOARD_RATE_LIMIT_ENABLED=False)

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        transport = ASGITransport(app=app)
        async with (
            AsyncClient(transport=transport, base_url="http://test") as alice,
            AsyncClient(transport=transport, base_url="http://test") as bob,
        ):
            registered = await alice.post(
                "/api/auth/register",
                json={"username": "alice-isolation", "password": "alice-password-123"},
            )
            assert registered.status_code == 201
            alice.headers["Authorization"] = f"Bearer {registered.json()['access_token']}"
            thread = await alice.post("/api/threads", json={"title": "Alice only"})
            assert thread.status_code == 201

            registered = await bob.post(
                "/api/auth/register",
                json={"username": "bob-isolation", "password": "bob-password-12345"},
            )
            assert registered.status_code == 201
            bob.headers["Authorization"] = f"Bearer {registered.json()['access_token']}"
            hidden = await bob.get(f"/api/threads/{thread.json()['id']}/messages")
            assert hidden.status_code == 404
    finally:
        app.dependency_overrides.clear()


async def test_password_sessions_isolate_run_status_events_stream_and_cancel(
    db_session: AsyncSession,
) -> None:
    settings = Settings(DAYBOARD_AUTH_MODE="password", DAYBOARD_RATE_LIMIT_ENABLED=False)
    dispatcher = RecordingDispatcher()

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_command_dispatcher] = lambda: dispatcher
    from north.runtime import MemoryStreamBridge

    from app.dependencies.resources import get_stream_bridge

    app.dependency_overrides[get_stream_bridge] = MemoryStreamBridge
    try:
        transport = ASGITransport(app=app)
        async with (
            AsyncClient(transport=transport, base_url="http://test") as alice,
            AsyncClient(transport=transport, base_url="http://test") as bob,
        ):
            registered = await alice.post(
                "/api/auth/register",
                json={"username": "alice-run", "password": "alice-run-password"},
            )
            assert registered.status_code == 201
            alice.headers["Authorization"] = f"Bearer {registered.json()['access_token']}"
            created = await alice.post(
                "/api/command-runs",
                json={"message": "安排明天八点的会议"},
            )
            assert created.status_code == 202
            run_id = created.json()["run_id"]
            assert dispatcher.enqueued == [UUID(run_id)]
            assert (await alice.get(f"/api/runs/{run_id}")).status_code == 200
            assert (await alice.get(f"/api/runs/{run_id}/events")).status_code == 200

            registered = await bob.post(
                "/api/auth/register",
                json={"username": "bob-run", "password": "bob-run-password-12"},
            )
            assert registered.status_code == 201
            bob.headers["Authorization"] = f"Bearer {registered.json()['access_token']}"
            assert (await bob.get(f"/api/runs/{run_id}")).status_code == 404
            assert (await bob.get(f"/api/runs/{run_id}/events")).status_code == 404
            assert (await bob.get(f"/api/runs/{run_id}/events/stream")).status_code == 404
            assert (await bob.post(f"/api/runs/{run_id}/cancel")).status_code == 404
            assert dispatcher.cancelled == []
    finally:
        app.dependency_overrides.clear()
