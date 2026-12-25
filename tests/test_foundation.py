import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.models import Base
from tests.sql import execute, fetch


async def test_models_match_the_migrated_schema():
    rows = await fetch(
        "SELECT table_name, column_name, is_nullable = 'YES' FROM information_schema.columns"
        " WHERE table_schema = 'public'"
    )
    actual = {(t, c): nullable for t, c, nullable in rows if t in Base.metadata.tables}
    expected = {
        (t.name, c.name): c.nullable for t in Base.metadata.tables.values() for c in t.columns
    }
    assert actual == expected


async def test_current_month_has_its_own_partition():
    names = {r[0] for r in await fetch("SELECT inhrelid::regclass::text FROM pg_inherits")}
    month = (await fetch("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYYMM')"))[0][0]
    assert {f"order_events_{month}", f"rider_location_history_{month}"} <= names


@pytest.mark.parametrize("active", [-1, 3])
async def test_rider_load_is_bounded_by_the_database(active):
    await execute(
        "INSERT INTO users (id, email, password_hash, name, role)"
        " VALUES ('00000000-0000-0000-0000-000000000001', 'r@x.y', '!', 'R', 'RIDER')"
    )
    with pytest.raises(IntegrityError, match="ck_riders_active_within_capacity"):
        await execute(
            "INSERT INTO riders (id, name, active_orders, capacity)"
            " VALUES ('00000000-0000-0000-0000-000000000001', 'R', :n, 2)",
            n=active,
        )


STRONG = "x" * 40


@pytest.mark.parametrize(
    "values",
    [
        {},  # development JWT secret
        {"jwt_secret": STRONG, "eval_enabled": False},  # public webhook secret
        {"jwt_secret": STRONG, "webhook_secret": "whsec_real", "eval_enabled": True},
        {
            "jwt_secret": STRONG,
            "webhook_secret": "whsec_real",
            "eval_enabled": False,
            "cors_origins": "*",
        },
    ],
)
def test_production_refuses_unsafe_settings(values, monkeypatch):
    for name in ("JWT_SECRET", "WEBHOOK_SECRET", "EVAL_ENABLED"):
        monkeypatch.delenv(name)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production", **values)
