"""Direct database access for arranging and asserting."""

from sqlalchemy import text

from app.db import read_session, transaction


async def fetch(sql: str, **params) -> list:
    async with read_session() as session:
        return list((await session.execute(text(sql), params)).all())


async def scalar(sql: str, **params):
    return (await fetch(sql, **params))[0][0]


async def execute(sql: str, **params) -> None:
    async with transaction() as session:
        await session.execute(text(sql), params)
