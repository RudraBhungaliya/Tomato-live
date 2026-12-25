"""python -m app.workers.outbox_relay: publishes outbox_events to Redis Streams."""

import asyncio

from app.config import get_settings
from app.redis_client import get_redis
from app.services.outbox import observe_backlog, relay_batch
from app.workers.base import loop, run_worker


async def main(stop: asyncio.Event) -> None:
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(
            loop(
                "relay", stop, lambda: relay_batch(get_redis()), get_settings().outbox_poll_seconds
            )
        )
        tasks.create_task(loop("backlog", stop, observe_backlog, 5))


if __name__ == "__main__":
    run_worker("outbox_relay", main)
