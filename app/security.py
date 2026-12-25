"""Passwords, JWTs and webhook signatures."""

import base64
import hashlib
import hmac
import os
import time
from dataclasses import dataclass
from uuid import UUID

import jwt
from fastapi import Depends, Query, Request

from app.config import get_settings
from app.errors import AppError, forbidden
from app.state_machine import Role

SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)
    return "$".join(["scrypt", *(base64.b64encode(b).decode() for b in (salt, digest))])


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
    except ValueError:  # seeded accounts have no usable password
        return False
    actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), **SCRYPT)
    return hmac.compare_digest(actual, base64.b64decode(digest))


@dataclass(frozen=True)
class Principal:
    id: UUID
    role: Role
    expires_at: int


def create_token(user_id: UUID, role: str) -> str:
    s = get_settings()
    now = int(time.time())
    claims = {"sub": str(user_id), "role": role, "iat": now, "exp": now + s.jwt_ttl_seconds}
    return jwt.encode(claims, s.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> Principal:
    try:
        claims = jwt.decode(
            token,
            get_settings().jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "role", "exp"]},
        )
        return Principal(UUID(claims["sub"]), Role(claims["role"]), claims["exp"])
    except (jwt.InvalidTokenError, ValueError):
        raise unauthorized("Invalid or expired token") from None


def unauthorized(message: str) -> AppError:
    return AppError(401, "UNAUTHORIZED", message, headers={"WWW-Authenticate": "Bearer"})


def bearer_token(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token else None


def current_principal(request: Request) -> Principal:
    token = bearer_token(request)
    if not token:
        raise unauthorized("Missing bearer token")
    return decode_token(token)


def stream_principal(
    request: Request,
    access_token: str | None = Query(None, description="For EventSource, which cannot set headers"),
) -> Principal:
    token = bearer_token(request) or access_token
    if not token:
        raise unauthorized("Missing bearer token")
    return decode_token(token)


def require_role(*roles: Role):
    def check(principal: Principal = Depends(current_principal)) -> Principal:
        if principal.role not in roles:
            raise forbidden(f"Requires role: {', '.join(roles)}")
        return principal

    return check


def sign_webhook(raw_body: bytes, timestamp: int, secret: str | None = None) -> str:
    """`t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>." + raw body>`."""
    key = (secret or get_settings().webhook_secret).encode()
    digest = hmac.new(key, f"{timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def verify_webhook(raw_body: bytes, header: str | None) -> None:
    invalid = AppError(401, "INVALID_SIGNATURE", "Webhook signature is missing or invalid")
    if not header:
        raise invalid
    parts = [p.strip().partition("=") for p in header.split(",")]
    timestamps = [v for k, _, v in parts if k == "t"]
    # Several v1 values are allowed so the secret can be rotated without downtime.
    signatures = [v for k, _, v in parts if k == "v1"]
    if len(timestamps) != 1 or not (timestamps[0].isascii() and timestamps[0].isdigit()):
        raise invalid
    timestamp = int(timestamps[0][:12])
    expected = sign_webhook(raw_body, timestamp).partition("v1=")[2].encode()
    if not any(hmac.compare_digest(expected, s.encode()) for s in signatures):
        raise invalid
    if abs(time.time() - timestamp) > get_settings().webhook_tolerance_seconds:
        raise AppError(401, "STALE_SIGNATURE", "Webhook timestamp is outside the tolerance window")
