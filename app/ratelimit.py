"""Sliding-window rate limiting in Redis, per user when authenticated, otherwise per IP."""

import math
import time

from fastapi import Request, Response
from redis.exceptions import RedisError

from app.config import get_settings
from app.errors import AppError
from app.logs import describe, get_logger
from app.metrics import RATE_LIMITED
from app.redis_client import get_redis
from app.security import bearer_token, decode_token

log = get_logger()
WINDOW = 60
FAIL_OPEN_SECONDS = 5

# Weighted sum of the current and previous fixed windows: two keys instead of a log of
# every request. The {braces} keep both keys in one Redis Cluster slot.
SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then redis.call('EXPIRE', KEYS[1], ARGV[2]) end
local previous = tonumber(redis.call('GET', KEYS[2]) or '0')
return math.floor(previous * tonumber(ARGV[1])) + current
"""

_skip_until = 0.0


def limit(bucket: str, setting: str):
    async def check(request: Request, response: Response) -> None:
        allowed = getattr(get_settings(), setting)
        used = await enforce(bucket, _identity(request), allowed)
        response.headers["X-RateLimit-Limit"] = str(allowed)
        response.headers["X-RateLimit-Remaining"] = str(max(allowed - used, 0))

    return check


def _identity(request: Request) -> str:
    if token := bearer_token(request):
        try:
            return f"user:{decode_token(token).id}"
        except AppError:
            pass  # a garbage token must not buy a fresh allowance
    return f"ip:{request.client.host if request.client else 'unknown'}"


async def enforce(bucket: str, identity: str, allowed: int) -> int:
    global _skip_until
    if time.monotonic() < _skip_until:
        return 0
    now = time.time()
    window = int(now // WINDOW)
    weight = 1 - (now % WINDOW) / WINDOW
    prefix = f"rl:{{{bucket}:{identity}}}"
    try:
        used = await get_redis().eval(
            SCRIPT, 2, f"{prefix}:{window}", f"{prefix}:{window - 1}", weight, WINDOW * 2
        )
    except (RedisError, OSError) as exc:
        # Losing rate limiting briefly beats rejecting every order while Redis is down.
        _skip_until = time.monotonic() + FAIL_OPEN_SECONDS
        log.warning("rate_limit_unavailable", error=describe(exc))
        return 0
    if used > allowed:
        RATE_LIMITED.labels(bucket).inc()
        raise AppError(
            429,
            "RATE_LIMITED",
            "Too many requests, slow down",
            headers={
                "Retry-After": str(math.ceil(WINDOW - now % WINDOW)),
                "X-RateLimit-Limit": str(allowed),
                "X-RateLimit-Remaining": "0",
            },
        )
    return used


def limiter_healthy() -> bool:
    return time.monotonic() >= _skip_until
