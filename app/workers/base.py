"""Shared process scaffolding for workers: signals, loops, metrics, liveness."""

import asyncio
import random
import signal
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from prometheus_client import start_http_server

from app.config import get_settings
from app.db import dispose_engine
from app.logs import describe, get_logger, setup_logging
from app.metrics import WORKER_ERRORS
from app.redis_client import close_redis
from app.tracing import setup_tracing

log = get_logger()
HEARTBEAT_FILE = Path("/tmp/tomato-worker-heartbeat")
MAX_BACKOFF = 15


def beat() -> None:
    HEARTBEAT_FILE.write_text(str(time.time()))


async def sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), seconds)
    except TimeoutError:
        pass


def backoff(failures: int, base: float = 0.5) -> float:
    """Exponential with full-range jitter, so workers do not retry in lockstep."""
    return min(base * 2 ** min(failures, 10), MAX_BACKOFF) * random.uniform(0.5, 1.5)


async def loop(
    name: str, stop: asyncio.Event, step: Callable[[], Awaitable[int | None]], interval: float
) -> None:
    """Run `step` until stopped. A truthy result means there may be more work right now.

    The heartbeat is written on failures too: restarting a worker does not fix Postgres.
    """
    failures = 0
    while not stop.is_set():
        beat()
        try:
            busy = await step()
            failures = 0
        except Exception as exc:
            WORKER_ERRORS.labels(name).inc()
            wait = backoff(failures)
            failures += 1
            log.error("loop_failed", loop=name, error=describe(exc), retry_in=round(wait, 2))
            await sleep_or_stop(stop, wait)
            continue
        if not busy:
            await sleep_or_stop(stop, interval)


def run_worker(name: str, main: Callable[[asyncio.Event], Awaitable[None]]) -> None:
    async def runner() -> None:
        stop = asyncio.Event()
        running = asyncio.get_running_loop()
        for signum in (signal.SIGTERM, signal.SIGINT):
            running.add_signal_handler(signum, stop.set)
        log.info("worker_started", worker=name)
        try:
            await main(stop)
        finally:
            await close_redis()
            await dispose_engine()
            log.info("worker_stopped", worker=name)

    setup_logging(name)
    setup_tracing(name)
    if port := get_settings().worker_metrics_port:
        start_http_server(port)
    asyncio.run(runner())
