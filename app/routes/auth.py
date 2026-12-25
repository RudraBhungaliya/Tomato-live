import asyncio

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import read_session, transaction
from app.errors import conflict, not_found
from app.models import Rider, User
from app.ratelimit import limit
from app.schemas import LoginIn, RegisterIn, TokenOut, UserOut
from app.security import (
    Principal,
    create_token,
    current_principal,
    hash_password,
    unauthorized,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])
auth_limit = Depends(limit("auth", "rate_limit_auth_per_minute"))
# Verified when the email is unknown, so response time does not reveal which emails exist.
DUMMY_HASH = hash_password("unused")


def _token(user: User) -> TokenOut:
    return TokenOut(
        access_token=create_token(user.id, user.role),
        expires_in=get_settings().jwt_ttl_seconds,
        user=UserOut.model_validate(user),
    )


@router.post("/register", status_code=201, dependencies=[auth_limit])
async def register(body: RegisterIn) -> TokenOut:
    password_hash = await asyncio.to_thread(hash_password, body.password)
    try:
        async with transaction() as session:
            user = User(
                email=body.email, password_hash=password_hash, name=body.name, role=body.role
            )
            session.add(user)
            await session.flush()
            if body.role == "RIDER":
                session.add(Rider(id=user.id, name=body.name))
    except IntegrityError:
        raise conflict("EMAIL_TAKEN", "An account with this email already exists") from None
    return _token(user)


@router.post("/login", dependencies=[auth_limit])
async def login(body: LoginIn) -> TokenOut:
    async with read_session() as session:
        user = await session.scalar(select(User).where(func.lower(User.email) == body.email))
    stored = user.password_hash if user else DUMMY_HASH
    if not await asyncio.to_thread(verify_password, body.password, stored) or user is None:
        raise unauthorized("Incorrect email or password")
    return _token(user)


@router.get("/me")
async def me(principal: Principal = Depends(current_principal)) -> UserOut:
    async with read_session() as session:
        user = await session.get(User, principal.id)
    if user is None:
        raise not_found("User")
    return UserOut.model_validate(user)
