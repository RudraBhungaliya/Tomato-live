"""Rename the lifecycle to PLACED, ACCEPTED, ...; add surge and batching columns.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

STATUSES = {"PENDING_PAYMENT": "PLACED", "CONFIRMED": "ACCEPTED", "ASSIGNED": "READY"}
EVENTS = {
    "ORDER_CREATED": "ORDER_PLACED",
    "ORDER_CONFIRMED": "PAYMENT_SUCCEEDED",
    "ORDER_ASSIGNED": "OFFER_ACCEPTED",
    "OFFER_CREATED": "OFFER_SENT",
}


def _case(column: str, mapping: dict[str, str]) -> str:
    whens = " ".join(f"WHEN '{a}' THEN '{b}'" for a, b in mapping.items())
    return f"{column} = CASE {column} {whens} ELSE {column} END"


def _rename(statuses: dict[str, str], events: dict[str, str]) -> None:
    op.execute(f"UPDATE orders SET {_case('status', statuses)}")
    # A one-off rename of labels is the only time the audit log may be rewritten.
    op.execute("ALTER TABLE order_events DISABLE TRIGGER trg_order_events_append_only")
    op.execute(f"UPDATE order_events SET {_case('status', statuses)}, {_case('type', events)}")
    op.execute("ALTER TABLE order_events ENABLE TRIGGER trg_order_events_append_only")


def _status_check(values: str) -> None:
    op.execute(
        f"ALTER TABLE orders ADD CONSTRAINT orders_status_check CHECK (status IN ({values}))"
    )


def upgrade() -> None:
    op.execute("ALTER TABLE orders DROP CONSTRAINT orders_status_check")
    op.execute("ALTER TABLE orders DROP CONSTRAINT ck_orders_assigned_has_rider")
    _rename(STATUSES, EVENTS)
    _status_check("'PLACED','ACCEPTED','PREPARING','READY','PICKED_UP','DELIVERED','CANCELLED'")
    op.execute(
        "ALTER TABLE orders ADD CONSTRAINT ck_orders_moving_has_rider"
        " CHECK (status NOT IN ('PICKED_UP','DELIVERED') OR rider_id IS NOT NULL)"
    )
    op.execute(
        "ALTER TABLE orders ADD COLUMN surge_multiplier double precision NOT NULL DEFAULT 1.0"
        " CHECK (surge_multiplier BETWEEN 1 AND 2)"
    )
    op.execute("ALTER TABLE orders ADD COLUMN batch_order_id uuid REFERENCES orders(id)")
    op.execute("ALTER TABLE dispatch_offers ADD COLUMN batch_order_id uuid REFERENCES orders(id)")


def downgrade() -> None:
    op.execute("ALTER TABLE dispatch_offers DROP COLUMN batch_order_id")
    op.execute("ALTER TABLE orders DROP COLUMN batch_order_id")
    op.execute("ALTER TABLE orders DROP COLUMN surge_multiplier")
    op.execute("ALTER TABLE orders DROP CONSTRAINT ck_orders_moving_has_rider")
    op.execute("ALTER TABLE orders DROP CONSTRAINT orders_status_check")
    op.execute(
        "UPDATE orders SET status = 'ASSIGNED' WHERE status = 'READY' AND rider_id IS NOT NULL"
    )
    _rename(
        {"PLACED": "PENDING_PAYMENT", "ACCEPTED": "CONFIRMED"},
        {new: old for old, new in EVENTS.items()},
    )
    _status_check(
        "'PENDING_PAYMENT','CONFIRMED','PREPARING','READY','ASSIGNED','PICKED_UP','DELIVERED','CANCELLED'"
    )
    op.execute(
        "ALTER TABLE orders ADD CONSTRAINT ck_orders_assigned_has_rider"
        " CHECK (status NOT IN ('ASSIGNED','PICKED_UP','DELIVERED') OR rider_id IS NOT NULL)"
    )
