"""Deterministic actors for automated evaluation and the simulator."""

from uuid import UUID, uuid5

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload

from app.db import transaction
from app.models import MenuItem, Restaurant, Rider, User
from app.security import create_token
from app.state_machine import Role

NAMESPACE = UUID("7f1f0a52-8f0b-4d53-9b3e-0d6f5e3a1c77")
MENU = [("Margherita Pizza", 29900), ("Paneer Tikka", 24900), ("Masala Dosa", 12900)]
RESTAURANT_LAT, RESTAURANT_LNG = 12.9716, 77.5946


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


async def eval_actors(rider_count: int) -> dict:
    customer = _user("eval-customer", Role.CUSTOMER)
    owner = _user("eval-restaurant", Role.RESTAURANT)
    admin = _user("eval-admin", Role.ADMIN)
    riders = [_user(f"eval-rider-{n:03d}", Role.RIDER) for n in range(1, rider_count + 1)]
    restaurant_id = _id("restaurant")

    async with transaction() as session:
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('eval_actors'))"))

        async def ensure(model, rows):
            await session.execute(pg_insert(model).values(rows).on_conflict_do_nothing())

        await ensure(User, [customer, owner, admin, *riders])
        await ensure(Rider, [{"id": r["id"], "name": r["name"]} for r in riders])
        await ensure(
            Restaurant,
            [
                {
                    "id": restaurant_id,
                    "owner_id": owner["id"],
                    "name": "Tomato Test Kitchen",
                    "lat": RESTAURANT_LAT,
                    "lng": RESTAURANT_LNG,
                }
            ],
        )
        await ensure(
            MenuItem,
            [
                {"id": _id(name), "restaurant_id": restaurant_id, "name": name, "price": price}
                for name, price in MENU
            ],
        )
        restaurant = await session.scalar(
            select(Restaurant)
            .where(Restaurant.id == restaurant_id)
            .options(selectinload(Restaurant.menu))
        )

    return {
        "customer": _actor(customer),
        "restaurant": {**_actor(owner), "restaurant_id": restaurant_id},
        "admin": _actor(admin),
        "riders": [_actor(r) for r in riders],
        "restaurant_detail": restaurant,
    }
