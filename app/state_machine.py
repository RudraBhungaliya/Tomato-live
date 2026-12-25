"""Order lifecycle: which transitions exist and who may trigger them.

PLACED -> ACCEPTED -> (PREPARING) -> READY -> PICKED_UP -> DELIVERED, or CANCELLED before pickup.

Payment and rider assignment are facts about an order, not states: they live in
payment_status and rider_id. An order cannot be ACCEPTED before it is paid, nor PICKED_UP
before a rider has it.
"""

from enum import StrEnum

from app.errors import conflict, forbidden


class Role(StrEnum):
    CUSTOMER = "CUSTOMER"
    RESTAURANT = "RESTAURANT"
    RIDER = "RIDER"
    ADMIN = "ADMIN"
    SYSTEM = "SYSTEM"  # payments and dispatch; never a login role


class OrderStatus(StrEnum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    READY = "READY"
    PICKED_UP = "PICKED_UP"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class OfferStatus(StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    EXPIRED = "EXPIRED"
    SUPERSEDED = "SUPERSEDED"  # another rider won
    CANCELLED = "CANCELLED"


S, R = OrderStatus, Role
TERMINAL = frozenset({S.DELIVERED, S.CANCELLED})

KITCHEN = frozenset({R.RESTAURANT, R.ADMIN})
DELIVERY = frozenset({R.RIDER, R.ADMIN})
ANY_SIDE = KITCHEN | {R.CUSTOMER}

TRANSITIONS: dict[OrderStatus, dict[OrderStatus, frozenset[Role]]] = {
    S.PLACED: {S.ACCEPTED: KITCHEN, S.CANCELLED: ANY_SIDE},
    S.ACCEPTED: {S.PREPARING: KITCHEN, S.READY: KITCHEN, S.CANCELLED: ANY_SIDE},
    S.PREPARING: {S.READY: KITCHEN, S.CANCELLED: KITCHEN},
    S.READY: {S.PICKED_UP: DELIVERY, S.CANCELLED: KITCHEN},
    S.PICKED_UP: {S.DELIVERED: DELIVERY},
    S.DELIVERED: {},
    S.CANCELLED: {},
}


def check_transition(current: str, target: str, role: str) -> None:
    allowed = TRANSITIONS[OrderStatus(current)]
    if target not in allowed:
        raise conflict(
            "INVALID_TRANSITION",
            f"Order cannot move from {current} to {target}",
            {"from": current, "to": target, "allowed": sorted(allowed)},
        )
    if role not in allowed[OrderStatus(target)]:
        raise forbidden(f"{role} may not move an order from {current} to {target}")
