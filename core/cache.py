import json
from typing import Any, Optional

import redis.asyncio as redis

from core.settings import settings

redis_client = redis.Redis(
    host=settings.redis_host,
    port=settings.redis_port,
    db=settings.redis_db,
    decode_responses=True,
    socket_connect_timeout=0.3,
    socket_timeout=0.3,
)


async def cache_get(key: str) -> Optional[Any]:
    try:
        value = await redis_client.get(key)
        if value is None:
            return None
        return json.loads(value)
    except Exception:
        return None


async def cache_set(key: str, value: Any, ttl: int | None = None) -> None:
    try:
        await redis_client.set(key, json.dumps(value), ex=ttl or settings.redis_ttl)
    except Exception:
        pass


async def cache_delete_pattern(pattern: str) -> None:
    try:
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    except Exception:
        pass
