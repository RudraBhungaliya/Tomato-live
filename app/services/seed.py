"""Deterministic actors for automated evaluation and the simulator."""

import math
from uuid import UUID, uuid4, uuid5

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload

from app.db import transaction
from app.geo import KM_PER_DEGREE, Point
from app.models import MenuItem, Restaurant, Rider, User
from app.schemas import RestaurantDetail
from app.security import create_token
from app.services.locations import update_location
from app.state_machine import Role

NAMESPACE = UUID("7f1f0a52-8f0b-4d53-9b3e-0d6f5e3a1c77")
MENU = [("Margherita Pizza", 29900), ("Paneer Tikka", 24900), ("Masala Dosa", 12900)]
EXTRA_DISHES = {  # the first kitchen's menu is part of the evaluation contract, so it stays as is
    "Indiranagar Tandoor": [("Butter Naan", 5900), ("Dal Makhani", 21900), ("Mango Lassi", 9900)],
    "Koramangala Curry Co": [
        ("Chana Masala", 17900),
        ("Veg Biryani", 22900),
        ("Gulab Jamun", 8900),
    ],
    "Malleshwaram Dosa House": [("Idli Vada", 8900), ("Rava Dosa", 13900), ("Filter Coffee", 4900)],
    "Jayanagar Pizza Works": [("Farmhouse Pizza", 34900), ("Garlic Bread", 14900), ("Cola", 5900)],
}
# The first one is the kitchen returned as restaurant_detail.
KITCHENS = [
    ("Tomato Test Kitchen", 12.9716, 77.5946),
    ("Indiranagar Tandoor", 12.9784, 77.6408),
    ("Koramangala Curry Co", 12.9352, 77.6245),
    ("Malleshwaram Dosa House", 13.0035, 77.5700),
    ("Jayanagar Pizza Works", 12.9299, 77.5826),
]


def _kitchens(count: int) -> list[tuple[str, float, float]]:
    """The named ones, then as many plain ones as were asked for, in a row across the city."""
    more = range(len(KITCHENS) + 1, count + 1)
    return KITCHENS + [(f"Test Kitchen {n:03d}", 12.95 + 0.001 * n, 77.59) for n in more]


def _id(name: str) -> UUID:
    return uuid5(NAMESPACE, name)


def _user(name: str, role: Role) -> dict:
    return {
        "id": _id(name),
        "email": f"{name}@eval.tomato.invalid",
        "password_hash": "!",  # no password login
        "name": name.replace("-", " ").title(),
        "role": role,
    }


def _actor(user: dict) -> dict:
    return {
        "id": user["id"],
        "name": user["name"],
        "role": user["role"],
        "token": create_token(user["id"], user["role"]),
    }


async def eval_actors(
    rider_count: int, kitchen_count: int = 5, customer_count: int = 1, prefix: str = "eval"
) -> dict:
    # Ids of the first customer and kitchen predate the others and must not change.
    names = ["eval-customer", *(f"eval-customer-{n:03d}" for n in range(2, customer_count + 1))]
    customers = [_user(name, Role.CUSTOMER) for name in names]
    owner = _user("eval-restaurant", Role.RESTAURANT)
    admin = _user("eval-admin", Role.ADMIN)
    riders = [_user(f"{prefix}-rider-{n:03d}", Role.RIDER) for n in range(1, rider_count + 1)]
    kitchens = _kitchens(kitchen_count)
    kitchen_ids = [_id("restaurant"), *(_id(name) for name, *_ in kitchens[1:])]

    async with transaction() as session:
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('eval_actors'))"))

        async def ensure(model, rows):
            await session.execute(pg_insert(model).values(rows).on_conflict_do_nothing())

        await ensure(User, [*customers, owner, admin, *riders])
        await ensure(Rider, [{"id": r["id"], "name": r["name"]} for r in riders])
        await ensure(
            Restaurant,
            [
                {"id": id, "owner_id": owner["id"], "name": name, "lat": lat, "lng": lng}
                for id, (name, lat, lng) in zip(kitchen_ids, kitchens, strict=True)
            ],
        )
        await ensure(
            MenuItem,
            [
                {
                    "id": _id(dish if n == 0 else f"{id}:{dish}"),
                    "restaurant_id": id,
                    "name": dish,
                    "price": price,
                }
                for n, id in enumerate(kitchen_ids)
                for dish, price in MENU + EXTRA_DISHES.get(kitchens[n][0], [])
            ],
        )
        found = {
            r.id: r
            for r in await session.scalars(
                select(Restaurant)
                .where(Restaurant.id.in_(kitchen_ids))
                .options(selectinload(Restaurant.menu))
            )
        }
        capacity = dict(
            (
                await session.execute(
                    select(Rider.id, Rider.capacity).where(Rider.id.in_([r["id"] for r in riders]))
                )
            ).all()
        )

    owner_token = create_token(owner["id"], owner["role"])
    return {
        "customers": [_actor(c) for c in customers],
        "customer": _actor(customers[0]),
        "restaurant": {**_actor(owner), "restaurant_id": kitchen_ids[0]},
        "admin": _actor(admin),
        "riders": [{**_actor(r), "capacity": capacity[r["id"]]} for r in riders],
        "restaurant_detail": found[kitchen_ids[0]],
        "restaurants": [
            {**RestaurantDetail.model_validate(found[id]).model_dump(), "token": owner_token}
            for id in kitchen_ids[:kitchen_count]
        ],
    }


def _around(center: Point, index: int, count: int, reach_km: float) -> Point:
    """Spread points over a disc; each index is further from the center than the last."""
    km, angle = reach_km * index / count, index * 2.4
    lat, lng = center
    north, east = km * math.cos(angle), km * math.sin(angle)
    return (
        lat + north / KM_PER_DEGREE,
        lng + east / (KM_PER_DEGREE * math.cos(math.radians(lat))),
    )


async def new_actors(
    rider_count: int, kitchen_count: int, customer_count: int, near: Point | None, capacity: int
) -> dict:
    """Accounts nobody has used before. Each restaurant has an owner of its own."""
    run = uuid4().hex[:8]

    def users(kind: str, role: Role, count: int) -> list[dict]:
        return [_user(f"zone-{run}-{kind}-{n:03d}", role) for n in range(1, count + 1)]

    customers = users("customer", Role.CUSTOMER, customer_count)
    owners = users("kitchen", Role.RESTAURANT, kitchen_count)
    riders = users("rider", Role.RIDER, rider_count)
    admin = _user("eval-admin", Role.ADMIN)
    center = near or KITCHENS[0][1:]
    kitchens = []
    for n, owner in enumerate(owners):
        lat, lng = _around(center, n, kitchen_count, 0.5)
        menu = [
            MenuItem(id=uuid4(), name=dish, price=price, available=True)
            for dish, price in sorted(MENU)
        ]
        kitchens.append(
            Restaurant(
                id=uuid4(),
                owner_id=owner["id"],
                name=owner["name"],
                lat=lat,
                lng=lng,
                is_open=True,
                menu=menu,
            )
        )
    async with transaction() as session:
        await session.execute(pg_insert(User).values([admin]).on_conflict_do_nothing())
        await session.execute(pg_insert(User).values([*customers, *owners, *riders]))
        rows = [{"id": r["id"], "name": r["name"], "capacity": capacity} for r in riders]
        await session.execute(pg_insert(Rider).values(rows))
        session.add_all(kitchens)
    if near:
        for n, rider in enumerate(riders, 1):
            await update_location(rider["id"], *_around(near, n, rider_count, 1.5))

    details = [RestaurantDetail.model_validate(k) for k in kitchens]
    return {
        "customers": [_actor(c) for c in customers],
        "customer": _actor(customers[0]),
        "restaurant": {**_actor(owners[0]), "restaurant_id": kitchens[0].id},
        "admin": _actor(admin),
        "riders": [{**_actor(r), "capacity": capacity} for r in riders],
        "restaurant_detail": details[0],
        "restaurants": [
            {**detail.model_dump(), "token": _actor(owner)["token"]}
            for detail, owner in zip(details, owners, strict=True)
        ],
    }
