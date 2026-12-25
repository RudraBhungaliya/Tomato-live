import asyncio
import os
import signal
from contextlib import asynccontextmanager, nullcontext

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.db import dispose_engine
from app.errors import install_handlers
from app.logs import get_logger, setup_logging
from app.middleware import BodyLimitMiddleware, RequestContextMiddleware
from app.ratelimit import limit
from app.redis_client import close_redis
from app.routes import (
    auth,
    evaluation,
    ops,
    orders,
    overview,
    payments,
    restaurants,
    riders,
    support,
)
from app.sse import hub
from app.tracing import setup_tracing
from app.workers import dispatch_worker, location_flusher, offer_reaper, outbox_relay

log = get_logger()


def _drain_streams_on_shutdown() -> None:
    """Uvicorn waits for open responses before running lifespan shutdown, and SSE streams
    never finish by themselves. So close them as soon as the signal arrives."""
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        previous = signal.getsignal(signum)

        def handler(number, stack, previous=previous):
            loop.call_soon_threadsafe(hub.drain)
            if callable(previous):
                previous(number, stack)

        signal.signal(signum, handler)


@asynccontextmanager
async def _workers():
    """The background workers as tasks. They finish the job in hand before Redis closes."""
    stop = asyncio.Event()

    def ended(task: asyncio.Task) -> None:
        if not stop.is_set():  # their loops survive any outage, so this is a bug: restart
            log.critical("worker_died", worker=task.get_name(), exc_info=task.exception())
            os.kill(os.getpid(), signal.SIGTERM)

    tasks = []
    for worker in (outbox_relay, dispatch_worker, offer_reaper, location_flusher):
        task = asyncio.create_task(worker.main(stop), name=worker.__name__)
        task.add_done_callback(ended)
        tasks.append(task)
    try:
        yield
    finally:
        stop.set()
        await asyncio.gather(*tasks, return_exceptions=True)


@asynccontextmanager
async def lifespan(_: FastAPI):
    setup_logging("api")
    setup_tracing("api")
    await hub.start()
    _drain_streams_on_shutdown()
    embedded = get_settings().workers_in_api
    log.info("started", env=get_settings().app_env, workers_in_api=embedded)
    async with _workers() if embedded else nullcontext():
        yield
    await hub.stop()
    await close_redis()
    await dispose_engine()
    log.info("stopped")


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="Tomato Live",
        version="1.0.0",
        description="Food ordering with live dispatch and tracking.",
        lifespan=lifespan,
        docs_url="/docs" if s.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if s.docs_enabled else None,
    )
    install_handlers(app)
    default_limit = [Depends(limit("api", "rate_limit_per_minute"))]
    app.include_router(ops.router)
    app.include_router(payments.router)  # has its own, higher limit
    for module in (auth, restaurants, orders, riders, support, overview):
        app.include_router(module.router, dependencies=default_limit)
    if s.eval_enabled:
        app.include_router(evaluation.router, dependencies=default_limit)

    app.add_middleware(BodyLimitMiddleware, max_bytes=s.max_body_bytes)
    app.add_middleware(RequestContextMiddleware)
    # Added last, so it wraps everything: browsers can only read an error that has its headers.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origin_list,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
        expose_headers=[
            "X-Request-ID",
            "Idempotent-Replayed",
            "Retry-After",
            "X-RateLimit-Remaining",
        ],
    )
    return app


app = create_app()
