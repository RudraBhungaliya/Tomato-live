from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.db import read_session, transaction
from app.errors import forbidden, not_found
from app.models import DispatchOffer, Order, Restaurant, Rider
from app.routes.orders import SSE_HEADERS
from app.schemas import (
    AvailabilityIn,
    LocationIn,
    OfferList,
    OfferOut,
    OrderOut,
    RestaurantOut,
    RiderOut,
)
from app.security import Principal, current_principal, stream_principal
from app.services import dispatch, locations
from app.services.orders import lock_rider
from app.sse import rider_stream
from app.state_machine import Role

router = APIRouter(prefix="/api/riders/{rider_id}", tags=["riders"])


def offer_out(offer: DispatchOffer, order: Order, restaurant: Restaurant) -> OfferOut:
    return OfferOut(
        offer_id=offer.id,
        order_id=offer.order_id,
        rider_id=offer.rider_id,
        status=offer.status,
        distance_m=offer.distance_m,
        created_at=offer.created_at,
        expires_at=offer.expires_at,
        order_total=order.total,
        restaurant=RestaurantOut.model_validate(restaurant),
        delivery_address=order.delivery_address,
        is_batched=offer.batch_order_id is not None,
        batch_order_id=offer.batch_order_id,
    )


def _check_self(rider_id: UUID, principal: Principal) -> None:
    if principal.role != Role.RIDER or principal.id != rider_id:
        raise forbidden("Riders can only act for themselves")


def self_only(rider_id: UUID, principal: Principal = Depends(current_principal)) -> UUID:
    _check_self(rider_id, principal)
    return rider_id


def self_or_admin(rider_id: UUID, principal: Principal = Depends(current_principal)) -> UUID:
    if principal.role != Role.ADMIN:
        _check_self(rider_id, principal)
    return rider_id


@router.get("")
async def get_rider(rider_id: UUID = Depends(self_or_admin)) -> RiderOut:
    async with read_session() as session:
        rider = await session.get(Rider, rider_id)
    if rider is None:
        raise not_found("Rider")
    return RiderOut.model_validate(rider)


@router.post("/location", status_code=204)
async def update_location(body: LocationIn, rider_id: UUID = Depends(self_only)) -> None:
    """Hot path: one Redis round trip, no Postgres."""
    await locations.update_location(rider_id, body.lat, body.lng)


@router.patch("/availability")
async def set_availability(body: AvailabilityIn, rider_id: UUID = Depends(self_only)) -> RiderOut:
    async with transaction() as session:
        rider = await lock_rider(session, rider_id)
        rider.online = body.online
    if not body.online:
        await locations.forget_location(rider_id)
    return RiderOut.model_validate(rider)


@router.get("/offers")
async def list_offers(rider_id: UUID = Depends(self_or_admin)) -> OfferList:
    return OfferList(offers=[offer_out(*row) for row in await dispatch.open_offers(rider_id)])


@router.get("/offers/stream", response_class=StreamingResponse)
async def stream_offers(rider_id: UUID, principal: Principal = Depends(stream_principal)):
    """Server-sent events: the rider's full list of open offers whenever it changes."""
    _check_self(rider_id, principal)
    return StreamingResponse(
        rider_stream(rider_id, principal), media_type="text/event-stream", headers=SSE_HEADERS
    )


@router.post("/offers/{offer_id}/accept")
async def accept(offer_id: UUID, rider_id: UUID = Depends(self_only)) -> OrderOut:
    return OrderOut.model_validate(await dispatch.accept_offer(offer_id, rider_id))


@router.post("/offers/{offer_id}/decline", status_code=204)
async def decline(offer_id: UUID, rider_id: UUID = Depends(self_only)) -> None:
    await dispatch.decline_offer(offer_id, rider_id)
