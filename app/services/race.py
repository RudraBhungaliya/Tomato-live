"""The race demo: many riders accept one order at the same moment.

The accepts are real requests to the public endpoint (routing, tokens, row locks and all).
They are sent from inside the API because a browser only opens six connections per host,
which would quietly turn twenty parallel requests into a queue.
"""

import asyncio
import random
import time
from datetime import timedelta
from uuid import UUID, uuid4

import httpx2
from pydantic import BaseModel
from sqlalchemy import func, select

from app.config import get_settings
from app.db import read_session, transaction
from app.models import DispatchOffer
from app.schemas import OrderCreate, OrderItemIn, PaymentData, PaymentWebhook
from app.security import decode_token
from app.services.events import record_event
from app.services.orders import apply_transition, change_status, create_order, lock_order
from app.services.payments import process_payment
from app.services.seed import eval_actors
from app.state_machine import OfferStatus, OrderStatus, Role


class Racer(BaseModel):
    rider: str
    status: int
    code: str
    ms: float


class RaceResult(BaseModel):
    order_id: UUID
    winners: int
    blocked: int
    accepted_rows_in_database: int
    total_ms: float
    racers: list[Racer]


async def _open_race_order(actors: dict) -> tuple[UUID, list[UUID]]:
    kitchen = actors["restaurant_detail"]
    body = OrderCreate(
        restaurant_id=kitchen.id,
        items=[OrderItemIn(menu_item_id=kitchen.menu[0].id, quantity=1)],
        delivery_address="Race lab",
    )
    order, _ = await create_order(actors["customer"]["id"], body, None)
    paid = PaymentWebhook(
        id=f"evt_race_{uuid4().hex}",
        type="payment.succeeded",
        data=PaymentData(order_id=order.id, amount=order.total),
    )
    await process_payment(paid, paid.model_dump(mode="json"))
    async with transaction() as session:
        order = await lock_order(session, order.id)
        await apply_transition(session, order, OrderStatus.ACCEPTED, Role.RESTAURANT)
        await apply_transition(session, order, OrderStatus.READY, Role.RESTAURANT)
        # Same transaction as READY, so the dispatch worker finds the offers and stands down.
        now = await session.scalar(select(func.clock_timestamp()))
        order.dispatch_round = 1
        offers = [
            DispatchOffer(
                id=uuid4(),
                order_id=order.id,
                rider_id=rider["id"],
                round=1,
                status=OfferStatus.PENDING,
                distance_m=0,
                created_at=now,
                expires_at=now + timedelta(seconds=get_settings().offer_ttl_seconds),
            )
            for rider in actors["riders"]
        ]
        session.add_all(offers)
        await session.flush()
        names = [r["name"] for r in actors["riders"]]
        await record_event(
            session, order, "OFFER_SENT", Role.SYSTEM, {"round": 1, "rider_names": names}
        )
    return order.id, [o.id for o in offers]


async def run_race(riders: int) -> RaceResult:
    from app.main import app  # the app imports this module's router

    # Riders of their own, so the race never fills up the ones on the map.
    actors = await eval_actors(riders, prefix="race")
    order_id, offer_ids = await _open_race_order(actors)
    start = asyncio.Event()

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://race"
    ) as client:

        async def accept(rider: dict, offer_id: UUID) -> Racer:
            await start.wait()
            began = time.perf_counter()
            response = await client.post(
                f"/api/riders/{rider['id']}/offers/{offer_id}/accept",
                headers={"Authorization": f"Bearer {rider['token']}"},
            )
            ms = round((time.perf_counter() - began) * 1000, 1)
            won = response.status_code == 200
            code = "ACCEPTED" if won else response.json()["error"]["code"]
            return Racer(rider=rider["name"], status=response.status_code, code=code, ms=ms)

        entries = zip(actors["riders"], offer_ids, strict=True)
        entries = random.sample(list(entries), riders)  # no rider starts first every time
        tasks = [asyncio.create_task(accept(r, o)) for r, o in entries]
        await asyncio.sleep(0)
        began = time.perf_counter()
        start.set()
        racers = await asyncio.gather(*tasks)
        total_ms = round((time.perf_counter() - began) * 1000, 1)

    async with read_session() as session:
        rows = await session.scalar(
            select(func.count()).where(
                DispatchOffer.order_id == order_id, DispatchOffer.status == "ACCEPTED"
            )
        )
    admin = decode_token(actors["admin"]["token"])
    await change_status(order_id, OrderStatus.CANCELLED, admin, "Race demo finished")
    winners = sum(r.status == 200 for r in racers)
    return RaceResult(
        order_id=order_id,
        winners=winners,
        blocked=len(racers) - winners,
        accepted_rows_in_database=rows,
        total_ms=total_ms,
        racers=racers,
    )
