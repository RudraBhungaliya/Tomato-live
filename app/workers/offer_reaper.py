"""python -m app.workers.offer_reaper: expires offers and rescues stuck orders."""

import asyncio

from app.config import get_settings
from app.services.dispatch import audit_assignments, expire_offers, rescue_stuck_orders
from app.services.surge import refresh_surge
from app.workers.base import loop, run_worker


async def main(stop: asyncio.Event) -> None:
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(
            loop("expire", stop, expire_offers, get_settings().reaper_interval_seconds)
        )
        tasks.create_task(loop("surge", stop, refresh_surge, 2))
        tasks.create_task(loop("race_audit", stop, audit_assignments, 30))
        tasks.create_task(loop("watchdog", stop, rescue_stuck_orders, 10))


if __name__ == "__main__":
    run_worker("offer_reaper", main)
