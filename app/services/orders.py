"""Order creation and lifecycle.

Lock order everywhere is orders -> riders -> dispatch_offers. Locks are FOR NO KEY
UPDATE, so inserting rows that reference an order never blocks on (or deadlocks with) them.
"""

import hashlib
import json
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.db import read_session, transaction
from app.errors import AppError, conflict, forbidden, not_found
from app.metrics import OFFERS
from app.models import DispatchOffer, MenuItem, Order, OrderItem, Restaurant, Rider
from app.schemas import OrderCreate
from app.security import Principal
from app.services.events import enqueue_dispatch, notify_rider, record_event
from app.services.surge import current_surge
from app.state_machine import OfferStatus, OrderStatus, Role, check_transition


async def lock_order(session: AsyncSession, order_id: UUID) -> Order:
    order = await session.scalar(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if order is None:
        raise not_found("Order")
    return order


async def lock_rider(session: AsyncSession, rider_id: UUID) -> Rider:
    rider = await session.scalar(
        select(Rider)
        .where(Rider.id == rider_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if rider is None:
        raise not_found("Rider")
    return rider


async def close_pending_offers(
    session: AsyncSession, order_id: UUID, status: OfferStatus
) -> list[UUID]:
    """Resolve every open offer for an order. The caller holds the order lock."""
    riders = list(
        await session.scalars(
            update(DispatchOffer)
            .where(DispatchOffer.order_id == order_id, DispatchOffer.status == "PENDING")
            .values(status=status, responded_at=func.clock_timestamp())
            .returning(DispatchOffer.rider_id)
        )
    )
    for rider_id in riders:
        notify_rider(session, rider_id)
    if riders:
        OFFERS.labels(status.lower()).inc(len(riders))
    return riders


async def check_access(session: AsyncSession, order: Order, principal: Principal) -> None:
    match principal.role:
        case Role.ADMIN:
            return
        case Role.CUSTOMER if order.customer_id == principal.id:
            return
        case Role.RIDER if order.rider_id == principal.id:
            return
        case Role.RESTAURANT:
            owner = await session.scalar(
                select(Restaurant.owner_id).where(Restaurant.id == order.restaurant_id)
            )
            if owner == principal.id:
                return
    raise forbidden("You do not have access to this order")


async def get_order(session: AsyncSession, order_id: UUID, principal: Principal) -> Order:
    order = await session.scalar(
        select(Order).where(Order.id == order_id).options(selectinload(Order.items))
    )
    if order is None:
        raise not_found("Order")
    await check_access(session, order, principal)
    return order


async def list_orders(principal: Principal, status: OrderStatus | None, limit: int) -> list[Order]:
    query = (
        select(Order)
        .options(selectinload(Order.items))
        .order_by(Order.created_at.desc())
        .limit(limit)
    )
    if status:
        query = query.where(Order.status == status)
    match principal.role:
        case Role.CUSTOMER:
            query = query.where(Order.customer_id == principal.id)
        case Role.RIDER:
            query = query.where(Order.rider_id == principal.id)
        case Role.RESTAURANT:
            owned = select(Restaurant.id).where(Restaurant.owner_id == principal.id)
            query = query.where(Order.restaurant_id.in_(owned))
    async with read_session() as session:
        return list(await session.scalars(query))


def _request_hash(body: OrderCreate) -> str:
    canonical = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


async def _find_replay(
    session: AsyncSession, customer_id: UUID, key: str, request_hash: str
) -> Order | None:
    existing = await session.scalar(
        select(Order)
        .where(Order.customer_id == customer_id, Order.idempotency_key == key)
        .options(selectinload(Order.items))
    )
    if existing and existing.request_hash != request_hash:
        raise AppError(
            422,
            "IDEMPOTENCY_KEY_REUSED",
            "This Idempotency-Key was already used with a different request body",
        )
    return existing


async def create_order(
    customer_id: UUID, body: OrderCreate, idempotency_key: str | None
) -> tuple[Order, bool]:
    """Returns (order, replayed)."""
    request_hash = _request_hash(body)
    quantities: dict[UUID, int] = {}
    for item in body.items:
        quantities[item.menu_item_id] = quantities.get(item.menu_item_id, 0) + item.quantity

    surge = await current_surge()
    async with transaction() as session:
        if idempotency_key:
            replay = await _find_replay(session, customer_id, idempotency_key, request_hash)
            if replay:
                return replay, True

        restaurant = await session.get(Restaurant, body.restaurant_id)
        if restaurant is None:
            raise not_found("Restaurant")
        if not restaurant.is_open:
            raise conflict("RESTAURANT_CLOSED", "This restaurant is not taking orders")
        menu = {
            item.id: item
            for item in await session.scalars(
                select(MenuItem).where(
                    MenuItem.id.in_(quantities),
                    MenuItem.restaurant_id == restaurant.id,
                    MenuItem.available,
                )
            )
        }
        if missing := [str(i) for i in quantities if i not in menu]:
            raise AppError(
                422, "ITEM_UNAVAILABLE", "Some items are not available", {"menu_item_ids": missing}
            )

        order_id = uuid4()
        # Two identical requests can both pass the lookup above. The unique constraint
        # decides: the loser waits here for the winner to commit, then inserts nothing.
        inserted = await session.scalar(
            pg_insert(Order)
            .values(
                id=order_id,
                customer_id=customer_id,
                restaurant_id=restaurant.id,
                status=OrderStatus.PLACED,
                surge_multiplier=surge,
                payment_status="PENDING",
                total=sum(menu[i].price * q for i, q in quantities.items()),
                currency="INR",
                delivery_address=body.delivery_address,
                delivery_lat=body.delivery_lat,
                delivery_lng=body.delivery_lng,
                idempotency_key=idempotency_key,
                request_hash=request_hash if idempotency_key else None,
            )
            .on_conflict_do_nothing(constraint="uq_orders_customer_idempotency")
            .returning(Order.id)
        )
        if inserted is None:
            replay = await _find_replay(session, customer_id, idempotency_key, request_hash)
            return replay, True
        session.add_all(
            OrderItem(
                order_id=order_id,
                menu_item_id=i,
                name=menu[i].name,
                unit_price=menu[i].price,
                quantity=q,
            )
            for i, q in quantities.items()
        )
        await session.flush()
        order = await session.scalar(
            select(Order).where(Order.id == order_id).options(selectinload(Order.items))
        )
        await record_event(session, order, "ORDER_PLACED", Role.CUSTOMER, {"total": order.total})
        return order, False


async def apply_transition(
    session: AsyncSession,
    order: Order,
    target: OrderStatus,
    actor: Role,
    data: dict | None = None,
) -> None:
    """Move a locked order to `target` and apply everything that must commit with it."""
    check_transition(order.status, target, actor)
    if target == OrderStatus.ACCEPTED and order.payment_status != "PAID":
        raise conflict("PAYMENT_REQUIRED", "This order has not been paid yet")
    if target == OrderStatus.PICKED_UP and order.rider_id is None:
        raise conflict("NO_RIDER_ASSIGNED", "No rider has accepted this order yet")
    now = await session.scalar(select(func.clock_timestamp()))
    order.status = target
    order.updated_at = now
    if target == OrderStatus.READY:
        order.ready_at = now
        order.dispatch_deadline_at = now + timedelta(
            seconds=get_settings().dispatch_watchdog_seconds
        )
        await enqueue_dispatch(session, order.id, "ready")
    elif target in (OrderStatus.DELIVERED, OrderStatus.CANCELLED):
        order.dispatch_deadline_at = None
        if order.rider_id:
            rider = await lock_rider(session, order.rider_id)
            rider.active_orders -= 1
        if target == OrderStatus.CANCELLED:
            await close_pending_offers(session, order.id, OfferStatus.CANCELLED)
            if order.payment_status == "PAID":
                order.payment_status = "REFUND_DUE"
    await session.flush()
    await record_event(session, order, f"ORDER_{target}", actor, data)


async def change_status(
    order_id: UUID, target: OrderStatus, principal: Principal, reason: str | None = None
) -> Order:
    async with transaction() as session:
        order = await lock_order(session, order_id)
        await check_access(session, order, principal)
        await apply_transition(
            session, order, target, principal.role, {"reason": reason} if reason else None
        )
        await session.refresh(order, ["items"])
        return order
