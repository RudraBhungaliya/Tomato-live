"""Operator commands: python -m app.cli <command>."""

import argparse
import asyncio
import getpass
import json
import os

from app.db import dispose_engine, transaction
from app.models import User
from app.redis_client import DISPATCH_DLQ, DISPATCH_STREAM, close_redis, get_redis
from app.security import hash_password
from app.state_machine import Role


async def create_admin(email: str, name: str) -> None:
    password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Password: ")
    if len(password) < 8:
        raise SystemExit("Password must be at least 8 characters")
    async with transaction() as session:
        session.add(
            User(
                email=email.strip().lower(),
                name=name,
                role=Role.ADMIN,
                password_hash=hash_password(password),
            )
        )
    print(f"Created admin {email}")


async def dlq_list(limit: int) -> None:
    for id, fields in await get_redis().xrange(DISPATCH_DLQ, count=limit):
        print(json.dumps({"id": id, **fields}))


async def dlq_replay() -> None:
    redis, replayed = get_redis(), 0
    while entries := await redis.xrange(DISPATCH_DLQ, count=100):
        async with redis.pipeline(transaction=True) as pipe:
            for id, fields in entries:
                message = {k: v for k, v in fields.items() if k not in ("error", "failed_at")}
                pipe.xadd(DISPATCH_STREAM, {**message, "attempt": 0})
                pipe.xdel(DISPATCH_DLQ, id)
            await pipe.execute()
        replayed += len(entries)
    print(f"Replayed {replayed} message(s)")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help="password from ADMIN_PASSWORD or a prompt")
    admin.add_argument("email")
    admin.add_argument("--name", default="Admin")
    listing = commands.add_parser("dlq-list", help="show dead-lettered dispatch messages")
    listing.add_argument("--limit", type=int, default=50)
    commands.add_parser("dlq-replay", help="put every dead-lettered message back on the stream")
    args = parser.parse_args()

    async def run() -> None:
        try:
            if args.command == "create-admin":
                await create_admin(args.email, args.name)
            elif args.command == "dlq-list":
                await dlq_list(args.limit)
            else:
                await dlq_replay()
        finally:
            await close_redis()
            await dispose_engine()

    asyncio.run(run())


if __name__ == "__main__":
    main()
