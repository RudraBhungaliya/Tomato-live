"""Matching READY orders to riders: create offers, accept, decline, expire."""

import random
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, update

from app.config import get_settings
from app.db import read_session, transaction
from app.errors import conflict, not_found
from app.metrics import ASSIGN_LATENCY, DISPATCH_LATENCY, OFFERS, REDISPATCHED
from app.models import DispatchOffer, Order, Restaurant, Rider
from app.services.events import enqueue_dispatch, notify_rider, record_event
from app.services.locations import nearby_riders
from app.services.orders import apply_transition, close_pending_offers, lock_order, lock_rider
from app.state_machine import OfferStatus, OrderStatus, Role

CANDIDATE_LIMIT = 50
METRES_PER_ACTIVE_ORDER = 500  # a busy rider ranks as if this much further away
MAX_NO_RIDER_BACKOFF = 30


async def dispatch_order(order_id: UUID) -> str:
    """Offer an order to the best nearby riders. Safe to call any number of times."""
    s = get_settings()
    async with read_session() as session:
        row = (
            await session.execute(
                select(Order.status, Order.dispatch_round, Restaurant.lat, Restaurant.lng)
                .join(Restaurant, Restaurant.id == Order.restaurant_id)
                .where(Order.id == order_id)
            )
        ).one_or_none()
    if row is None or row.status != OrderStatus.READY:
        return "skipped"

    radius = min(s.dispatch_radius_km * 2 ** min(row.dispatch_round, 10), s.dispatch_max_radius_km)
    distances = dict(await nearby_riders(row.lat, row.lng, radius, CANDIDATE_LIMIT))

    async with transaction() as session:
        order = await lock_order(session, order_id)
        if order.status != OrderStatus.READY:
            return "skipped"
        history = (
            await session.execute(
                select(DispatchOffer.rider_id, DispatchOffer.status).where(
                    DispatchOffer.order_id == order_id
                )
            )
        ).all()
        if any(h.status == OfferStatus.PENDING for h in history):
            return "duplicate"  # at-least-once delivery: this round already has offers
        declined = {h.rider_id for h in history if h.status == OfferStatus.DECLINED}
        ignored = {h.rider_id for h in history if h.status == OfferStatus.EXPIRED}

        open_offers = (
            select(func.count())
            .where(DispatchOffer.rider_id == Rider.id, DispatchOffer.status == "PENDING")
            .scalar_subquery()
        )
        riders = list(
            await session.scalars(
                select(Rider).where(
                    Rider.id.in_(distances.keys() - declined),
                    Rider.online,
                    Rider.active_orders + open_offers < Rider.capacity,
                )
            )
        )
        # Riders who let an earlier offer lapse are asked again only after fresh ones.
        riders.sort(
            key=lambda r: (
                r.id in ignored,
                distances[r.id] + METRES_PER_ACTIVE_ORDER * r.active_orders,
            )
        )
        chosen = riders[: s.dispatch_fanout]
        now = await session.scalar(select(func.clock_timestamp()))
        first_round = order.dispatch_round == 0
        order.dispatch_round += 1

        if not chosen:
            delay = min(2 ** min(order.dispatch_round, 10), MAX_NO_RIDER_BACKOFF)
            delay *= random.uniform(0.8, 1.2)
            order.dispatch_deadline_at = now + timedelta(
                seconds=delay + s.dispatch_watchdog_seconds
            )
            await enqueue_dispatch(session, order.id, "no_riders", delay)
            if first_round:  # retries would only repeat the same entry
                await record_event(session, order, "DISPATCH_NO_RIDERS", Role.SYSTEM)
            return "no_riders"

        expires_at = now + timedelta(seconds=s.offer_ttl_seconds)
        order.dispatch_deadline_at = expires_at + timedelta(seconds=s.dispatch_watchdog_seconds)
        session.add_all(
            DispatchOffer(
                id=uuid4(),
                order_id=order.id,
                rider_id=rider.id,
                round=order.dispatch_round,
                status=OfferStatus.PENDING,
                distance_m=round(distances[rider.id]),
                created_at=now,
                expires_at=expires_at,
            )
            for rider in chosen
        )
        await session.flush()
        for rider in chosen:
            notify_rider(session, rider.id)
        await record_event(
            session,
            order,
            "OFFER_CREATED",
            Role.SYSTEM,
            {"round": order.dispatch_round, "rider_ids": [str(r.id) for r in chosen]},
        )
        waited = (now - order.ready_at).total_seconds()

    OFFERS.labels("created").inc(len(chosen))
    if first_round:
        DISPATCH_LATENCY.observe(waited)
    return "offered"


async def _offer_order_id(session, offer_id: UUID, rider_id: UUID) -> UUID:
    order_id = await session.scalar(
        select(DispatchOffer.order_id).where(
            DispatchOffer.id == offer_id, DispatchOffer.rider_id == rider_id
        )
    )
    if order_id is None:
        raise not_found("Offer")
    return order_id


async def _lock_offer(session, offer_id: UUID) -> DispatchOffer:
    return await session.scalar(
        select(DispatchOffer).where(DispatchOffer.id == offer_id).with_for_update(key_share=True)
    )


async def accept_offer(offer_id: UUID, rider_id: UUID) -> Order:
    async with transaction() as session:
        order = await lock_order(session, await _offer_order_id(session, offer_id, rider_id))
        rider = await lock_rider(session, rider_id)
        offer = await _lock_offer(session, offer_id)
        # now() is frozen at transaction start; we may have queued for the locks since then.
        now = await session.scalar(select(func.clock_timestamp()))

        if offer.status == OfferStatus.ACCEPTED:  # the rider's app retried
            await session.refresh(order, ["items"])
            return order
        if order.status == OrderStatus.CANCELLED:
            raise conflict("ORDER_CANCELLED", "This order was cancelled")
        if order.status != OrderStatus.READY:
            raise conflict("ORDER_ALREADY_ASSIGNED", "Another rider already took this order")
        if offer.status == OfferStatus.EXPIRED or (
            offer.status == OfferStatus.PENDING and offer.expires_at <= now
        ):
            raise conflict("OFFER_EXPIRED", "This offer has expired")
        if offer.status != OfferStatus.PENDING:
            raise conflict("OFFER_NOT_PENDING", f"This offer is {offer.status}")
        if rider.active_orders >= rider.capacity:
            raise conflict("RIDER_AT_CAPACITY", "You already have the maximum number of orders")

        offer.status = OfferStatus.ACCEPTED
        offer.responded_at = now
        rider.active_orders += 1
        order.rider_id = rider.id
        await session.flush()
        await close_pending_offers(session, order.id, OfferStatus.SUPERSEDED)
        if rider.active_orders >= rider.capacity:
            await _lapse_open_offers(session, rider.id)
        notify_rider(session, rider.id)
        await apply_transition(
            session,
            order,
            OrderStatus.ASSIGNED,
            Role.SYSTEM,
            {"rider_id": str(rider.id), "rider_name": rider.name},
        )
        await session.refresh(order, ["items"])
        waited = (order.assigned_at - order.ready_at).total_seconds()
    OFFERS.labels("accepted").inc()
    ASSIGN_LATENCY.observe(waited)
    return order


async def _lapse_open_offers(session, rider_id: UUID) -> None:
    """A full rider cannot take these, so let the reaper move those orders on right away.

    They belong to orders we have not locked, hence SKIP LOCKED: waiting here could deadlock
    with another accept. An offer that is skipped simply runs out its normal time.
    """
    open_ids = await session.scalars(
        select(DispatchOffer.id)
        .where(DispatchOffer.rider_id == rider_id, DispatchOffer.status == "PENDING")
        .with_for_update(key_share=True, skip_locked=True)
    )
    await session.execute(
        update(DispatchOffer)
        .where(DispatchOffer.id.in_(list(open_ids)))
        .values(expires_at=func.clock_timestamp())
        .execution_options(synchronize_session=False)
    )


async def decline_offer(offer_id: UUID, rider_id: UUID) -> DispatchOffer:
    async with transaction() as session:
        order = await lock_order(session, await _offer_order_id(session, offer_id, rider_id))
        offer = await _lock_offer(session, offer_id)
        if offer.status == OfferStatus.DECLINED:
            return offer
        if offer.status != OfferStatus.PENDING:
            raise conflict("OFFER_NOT_PENDING", f"This offer is {offer.status}")
        offer.status = OfferStatus.DECLINED
        offer.responded_at = await session.scalar(select(func.clock_timestamp()))
        await session.flush()
        notify_rider(session, rider_id)
        await record_event(
            session, order, "OFFER_DECLINED", Role.RIDER, {"rider_id": str(rider_id)}
        )
        await _redispatch_if_idle(session, order, "declined")
    OFFERS.labels("declined").inc()
    return offer


async def _redispatch_if_idle(session, order: Order, reason: str) -> None:
    """Start the next round once nobody is left deciding on this one."""
    still_open = await session.scalar(
        select(DispatchOffer.id)
        .where(DispatchOffer.order_id == order.id, DispatchOffer.status == "PENDING")
        .limit(1)
    )
    if still_open is None and order.status == OrderStatus.READY:
        await enqueue_dispatch(session, order.id, reason)


async def _lock_available_orders(session, order_ids) -> list[Order]:
    """Lock what we can; an order being accepted right now is left for the next tick."""
    return list(
        await session.scalars(
            select(Order)
            .where(Order.id.in_(order_ids))
            .order_by(Order.id)
            .with_for_update(key_share=True, skip_locked=True)
        )
    )


async def expire_offers(batch: int = 200) -> int:
    expired_total = 0
    async with transaction() as session:
        due = await session.scalars(
            select(DispatchOffer.order_id)
            .where(DispatchOffer.status == "PENDING", DispatchOffer.expires_at <= func.now())
            .order_by(DispatchOffer.expires_at)
            .limit(batch)
        )
        for order in await _lock_available_orders(session, set(due)):
            riders = list(
                await session.scalars(
                    update(DispatchOffer)
                    .where(
                        DispatchOffer.order_id == order.id,
                        DispatchOffer.status == "PENDING",
                        DispatchOffer.expires_at <= func.clock_timestamp(),
                    )
                    .values(status=OfferStatus.EXPIRED, responded_at=func.clock_timestamp())
                    .returning(DispatchOffer.rider_id)
                )
            )
            if not riders:
                continue
            expired_total += len(riders)
            for rider_id in riders:
                notify_rider(session, rider_id)
            await record_event(
                session,
                order,
                "OFFER_EXPIRED",
                Role.SYSTEM,
                {"rider_ids": [str(r) for r in riders]},
            )
            await _redispatch_if_idle(session, order, "expired")
    if expired_total:
        OFFERS.labels("expired").inc(expired_total)
    return expired_total


async def rescue_stuck_orders(batch: int = 200) -> int:
    """Watchdog: re-dispatch READY orders whose job was lost after leaving the outbox.

    Covers Redis losing its data and messages that ended up in the dead letter queue.
    """
    watchdog = timedelta(seconds=get_settings().dispatch_watchdog_seconds)
    rescued = 0
    async with transaction() as session:
        due = await session.scalars(
            select(Order.id)
            .where(Order.status == "READY", Order.dispatch_deadline_at <= func.now())
            .order_by(Order.dispatch_deadline_at)
            .limit(batch)
        )
        now = await session.scalar(select(func.now()))
        for order in await _lock_available_orders(session, set(due)):
            if order.status != OrderStatus.READY or order.dispatch_deadline_at > now:
                continue
            order.dispatch_deadline_at = now + watchdog
            await enqueue_dispatch(session, order.id, "watchdog")
            rescued += 1
    if rescued:
        REDISPATCHED.inc(rescued)
    return rescued


async def open_offers(rider_id: UUID) -> list[tuple[DispatchOffer, Order, Restaurant]]:
    async with read_session() as session:
        rows = await session.execute(
            select(DispatchOffer, Order, Restaurant)
            .join(Order, Order.id == DispatchOffer.order_id)
            .join(Restaurant, Restaurant.id == Order.restaurant_id)
            .where(
                DispatchOffer.rider_id == rider_id,
                DispatchOffer.status == "PENDING",
                DispatchOffer.expires_at > func.now(),
            )
            .order_by(DispatchOffer.expires_at)
        )
        return [tuple(row) for row in rows]
