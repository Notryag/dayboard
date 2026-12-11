from collections.abc import Awaitable, Callable


async def check_health(
    ping_database: Callable[[], Awaitable[None]],
    check_queue: Callable[[], Awaitable[dict[str, bool]]],
) -> dict[str, bool]:
    await ping_database()
    return await check_queue()
