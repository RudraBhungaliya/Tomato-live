from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.responses import StreamingResponse

from app.db import read_session
from app.schemas import CancelIn, OrderCreate, OrderEventOut, OrderOut, StatusChange
from app.security import Principal, current_principal, require_role, stream_principal
from app.services import orders
from app.services.events import events_after
from app.sse import order_stream
from app.state_machine import OrderStatus, Role

router = APIRouter(prefix="/api/orders", tags=["orders"])
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


@router.post("", status_code=201)
async def create_order(
    body: OrderCreate,
    response: Response,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=200)] = None,
    principal: Principal = Depends(require_role(Role.CUSTOMER)),
) -> OrderOut:
    """Repeating a request with the same `Idempotency-Key` returns the original order."""
    order, replayed = await orders.create_order(principal.id, body, idempotency_key)
    if replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return OrderOut.model_validate(order)


@router.get("")
async def list_orders(
    status: OrderStatus | None = None,
    limit: int = Query(50, ge=1, le=100),
    principal: Principal = Depends(current_principal),
) -> list[OrderOut]:
    rows = await orders.list_orders(principal, status, limit)
    return [OrderOut.model_validate(o) for o in rows]


@router.get("/{order_id}")
async def get_order(order_id: UUID, principal: Principal = Depends(current_principal)) -> OrderOut:
    async with read_session() as session:
        return OrderOut.model_validate(await orders.get_order(session, order_id, principal))


@router.post("/{order_id}/status")
@router.patch("/{order_id}/status", include_in_schema=False)
async def change_status(
    order_id: UUID, body: StatusChange, principal: Principal = Depends(current_principal)
) -> OrderOut:
    order = await orders.change_status(order_id, body.status, principal, body.reason)
    return OrderOut.model_validate(order)


@router.post("/{order_id}/cancel")
async def cancel_order(
    order_id: UUID,
    body: CancelIn | None = None,
    principal: Principal = Depends(current_principal),
) -> OrderOut:
    reason = body.reason if body else None
    order = await orders.change_status(order_id, OrderStatus.CANCELLED, principal, reason)
    return OrderOut.model_validate(order)


@router.get("/{order_id}/timeline")
async def timeline(
    order_id: UUID, principal: Principal = Depends(current_principal)
) -> list[OrderEventOut]:
    async with read_session() as session:
        order = await orders.get_order(session, order_id, principal)
        events = await events_after(session, order, 0, principal.role)
    return [OrderEventOut.model_validate(e) for e in events]


@router.get("/{order_id}/track", response_class=StreamingResponse)
@router.get("/{order_id}/events", response_class=StreamingResponse)
async def stream_order(
    order_id: UUID,
    last_event_id: Annotated[int | None, Header(ge=0)] = None,
    principal: Principal = Depends(stream_principal),
):
    """Server-sent events: `snapshot`, `status`, `location`, `end`. Resumes from Last-Event-ID.

    A new stream opens with the whole order as `snapshot` and its latest change as `status`.
    """
    async with read_session() as session:  # fail with a normal 403/404 before streaming
        await orders.get_order(session, order_id, principal)
    return StreamingResponse(
        order_stream(order_id, principal, last_event_id),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
