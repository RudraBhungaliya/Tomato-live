"""Arrival estimates for an order that has a rider."""

from uuid import UUID

from sqlalchemy import select

from app.geo import Point, estimate
from app.models import Order, Restaurant
from app.state_machine import OrderStatus


async def pickup_point(session, order_id: UUID) -> Point | None:
    row = (
        await session.execute(
            select(Restaurant.lat, Restaurant.lng)
            .join(Order, Order.restaurant_id == Restaurant.id)
            .where(Order.id == order_id)
        )
    ).one_or_none()
    return tuple(row) if row else None


def eta_fields(order: Order, pickup: Point, lat: float, lng: float, speed: float | None) -> dict:
    """Remaining trip: via the restaurant until pickup, then straight to the customer."""
    stops = [(lat, lng)]
    if order.status != OrderStatus.PICKED_UP:
        stops.append(pickup)
    if order.dropoff:
        stops.append(order.dropoff)
    if len(stops) == 1:  # picked up, but the customer sent no coordinates
        return {"distance_km": None, "eta_seconds": None, "speed_kmh": speed}
    eta = estimate(stops, speed)
    return {"distance_km": eta.distance_km, "eta_seconds": eta.seconds, "speed_kmh": eta.speed_kmh}
