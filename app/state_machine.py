"""Order lifecycle: which transitions exist and who may trigger them.

PENDING_PAYMENT -> CONFIRMED -> PREPARING -> READY -> ASSIGNED -> PICKED_UP -> DELIVERED
Every state before PICKED_UP can also move to CANCELLED, depending on the actor.
"""

from enum import StrEnum

from app.errors import conflict, forbidden


class Role(StrEnum):
    CUSTOMER = "CUSTOMER"
    RESTAURANT = "RESTAURANT"
    RIDER = "RIDER"
    ADMIN = "ADMIN"
    SYSTEM = "SYSTEM"  # payment webhook and offer acceptance; never a login role


class OrderStatus(StrEnum):
    PENDING_PAYMENT = "PENDING_PAYMENT"
    CONFIRMED = "CONFIRMED"
    PREPARING = "PREPARING"
    READY = "READY"
    ASSIGNED = "ASSIGNED"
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

TRANSITIONS: dict[OrderStatus, dict[OrderStatus, frozenset[Role]]] = {
    S.PENDING_PAYMENT: {
        S.CONFIRMED: frozenset({R.SYSTEM}),
        S.CANCELLED: frozenset({R.CUSTOMER, R.RESTAURANT, R.ADMIN}),
    },
    S.CONFIRMED: {
        S.PREPARING: frozenset({R.RESTAURANT, R.ADMIN}),
        S.CANCELLED: frozenset({R.CUSTOMER, R.RESTAURANT, R.ADMIN}),
    },
    S.PREPARING: {
        S.READY: frozenset({R.RESTAURANT, R.ADMIN}),
        S.CANCELLED: frozenset({R.RESTAURANT, R.ADMIN}),
    },
    S.READY: {
        S.ASSIGNED: frozenset({R.SYSTEM}),
        S.CANCELLED: frozenset({R.RESTAURANT, R.ADMIN}),
    },
    S.ASSIGNED: {
        S.PICKED_UP: frozenset({R.RIDER, R.ADMIN}),
        S.CANCELLED: frozenset({R.ADMIN}),
    },
    S.PICKED_UP: {S.DELIVERED: frozenset({R.RIDER, R.ADMIN})},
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
