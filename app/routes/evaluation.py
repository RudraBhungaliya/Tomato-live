"""Test actors with ready-made tokens. Only mounted when EVAL_ENABLED=true."""

from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.schemas import RestaurantDetail
from app.services.seed import eval_actors

router = APIRouter(prefix="/api/eval", tags=["evaluation"])


class Actor(BaseModel):
    id: UUID
    name: str
    role: str
    token: str


class RestaurantActor(Actor):
    restaurant_id: UUID


class Actors(BaseModel):
    customer: Actor
    restaurant: RestaurantActor
    admin: Actor
    riders: list[Actor]
    restaurant_detail: RestaurantDetail


@router.get("/actors")
@router.post("/actors", include_in_schema=False)
async def actors(riders: int = Query(5, ge=1, le=500)) -> Actors:
    """Idempotent: the same accounts are returned every time."""
    return Actors.model_validate(await eval_actors(riders), from_attributes=True)
