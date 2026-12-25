import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.db import read_session, transaction
from app.errors import conflict, not_found
from app.models import MenuItem, Restaurant, User
from app.schemas import RestaurantDetail, RestaurantIn, RestaurantOut
from app.security import hash_password, require_role
from app.state_machine import Role

router = APIRouter(prefix="/api/restaurants", tags=["restaurants"])


async def _load(session, restaurant_id: UUID) -> Restaurant:
    restaurant = await session.scalar(
        select(Restaurant)
        .where(Restaurant.id == restaurant_id)
        .options(selectinload(Restaurant.menu))
    )
    if restaurant is None:
        raise not_found("Restaurant")
    return restaurant


@router.get("")
async def list_restaurants(limit: int = Query(50, ge=1, le=100)) -> list[RestaurantOut]:
    async with read_session() as session:
        rows = await session.scalars(select(Restaurant).order_by(Restaurant.name).limit(limit))
        return [RestaurantOut.model_validate(r) for r in rows]


@router.get("/{restaurant_id}")
async def get_restaurant(restaurant_id: UUID) -> RestaurantDetail:
    async with read_session() as session:
        return RestaurantDetail.model_validate(await _load(session, restaurant_id))


@router.post("", status_code=201, dependencies=[Depends(require_role(Role.ADMIN))])
async def create_restaurant(body: RestaurantIn) -> RestaurantDetail:
    password_hash = await asyncio.to_thread(hash_password, body.owner_password)
    try:
        async with transaction() as session:
            owner = User(
                email=body.owner_email,
                password_hash=password_hash,
                name=body.name,
                role=Role.RESTAURANT,
            )
            session.add(owner)
            await session.flush()
            restaurant = Restaurant(
                owner_id=owner.id, name=body.name, lat=body.lat, lng=body.lng, is_open=True
            )
            session.add(restaurant)
            await session.flush()
            session.add_all(
                MenuItem(restaurant_id=restaurant.id, name=i.name, price=i.price) for i in body.menu
            )
            await session.flush()
            return RestaurantDetail.model_validate(await _load(session, restaurant.id))
    except IntegrityError:
        raise conflict("EMAIL_TAKEN", "An account with this email already exists") from None
