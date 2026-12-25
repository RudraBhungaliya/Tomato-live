"""Initial schema.

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

STATEMENTS = [
    """
    CREATE TABLE users (
        id uuid PRIMARY KEY,
        email varchar NOT NULL,
        password_hash varchar NOT NULL,
        name varchar NOT NULL,
        role varchar NOT NULL CHECK (role IN ('CUSTOMER','RESTAURANT','RIDER','ADMIN')),
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX uq_users_email ON users (lower(email))",
    """
    CREATE TABLE restaurants (
        id uuid PRIMARY KEY,
        owner_id uuid NOT NULL REFERENCES users(id),
        name varchar NOT NULL,
        lat double precision NOT NULL CHECK (lat BETWEEN -85.05 AND 85.05),
        lng double precision NOT NULL CHECK (lng BETWEEN -180 AND 180),
        is_open boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_restaurants_owner ON restaurants (owner_id)",
    """
    CREATE TABLE menu_items (
        id uuid PRIMARY KEY,
        restaurant_id uuid NOT NULL REFERENCES restaurants(id),
        name varchar NOT NULL,
        price integer NOT NULL CHECK (price > 0),
        available boolean NOT NULL DEFAULT true
    )
    """,
    "CREATE INDEX ix_menu_items_restaurant ON menu_items (restaurant_id)",
    """
    CREATE TABLE riders (
        id uuid PRIMARY KEY REFERENCES users(id),
        name varchar NOT NULL,
        online boolean NOT NULL DEFAULT true,
        active_orders integer NOT NULL DEFAULT 0,
        capacity integer NOT NULL DEFAULT 2 CHECK (capacity > 0),
        CONSTRAINT ck_riders_active_within_capacity
            CHECK (active_orders >= 0 AND active_orders <= capacity)
    )
    """,
    """
    CREATE TABLE orders (
        id uuid PRIMARY KEY,
        customer_id uuid NOT NULL REFERENCES users(id),
        restaurant_id uuid NOT NULL REFERENCES restaurants(id),
        rider_id uuid REFERENCES riders(id),
        status varchar NOT NULL CHECK (status IN (
            'PENDING_PAYMENT','CONFIRMED','PREPARING','READY',
            'ASSIGNED','PICKED_UP','DELIVERED','CANCELLED')),
        payment_status varchar NOT NULL
            CHECK (payment_status IN ('PENDING','PAID','FAILED','REFUND_DUE')),
        total integer NOT NULL CHECK (total > 0),
        currency varchar NOT NULL,
        delivery_address varchar NOT NULL,
        delivery_lat double precision,
        delivery_lng double precision,
        idempotency_key varchar,
        request_hash varchar,
        dispatch_round integer NOT NULL DEFAULT 0,
        dispatch_deadline_at timestamptz,
        ready_at timestamptz,
        assigned_at timestamptz,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_orders_customer_idempotency UNIQUE (customer_id, idempotency_key),
        CONSTRAINT ck_orders_assigned_has_rider
            CHECK (status NOT IN ('ASSIGNED','PICKED_UP','DELIVERED') OR rider_id IS NOT NULL)
    )
    """,
    "CREATE INDEX ix_orders_status_created ON orders (status, created_at)",
    "CREATE INDEX ix_orders_customer_created ON orders (customer_id, created_at DESC)",
    "CREATE INDEX ix_orders_restaurant_created ON orders (restaurant_id, created_at DESC)",
    "CREATE INDEX ix_orders_rider_created ON orders (rider_id, created_at DESC)",
    """
    CREATE INDEX ix_orders_dispatch_deadline ON orders (dispatch_deadline_at)
        WHERE status = 'READY'
    """,
    """
    CREATE TABLE order_items (
        id bigserial PRIMARY KEY,
        order_id uuid NOT NULL REFERENCES orders(id),
        menu_item_id uuid NOT NULL REFERENCES menu_items(id),
        name varchar NOT NULL,
        unit_price integer NOT NULL CHECK (unit_price > 0),
        quantity integer NOT NULL CHECK (quantity > 0)
    )
    """,
    "CREATE INDEX ix_order_items_order ON order_items (order_id)",
    """
    CREATE TABLE dispatch_offers (
        id uuid PRIMARY KEY,
        order_id uuid NOT NULL REFERENCES orders(id),
        rider_id uuid NOT NULL REFERENCES riders(id),
        round integer NOT NULL,
        status varchar NOT NULL CHECK (status IN (
            'PENDING','ACCEPTED','DECLINED','EXPIRED','SUPERSEDED','CANCELLED')),
        distance_m integer NOT NULL,
        created_at timestamptz NOT NULL,
        expires_at timestamptz NOT NULL,
        responded_at timestamptz,
        CONSTRAINT uq_offer_order_rider_round UNIQUE (order_id, rider_id, round)
    )
    """,
    """
    CREATE UNIQUE INDEX uq_one_accepted_offer_per_order ON dispatch_offers (order_id)
        WHERE status = 'ACCEPTED'
    """,
    # status is constant inside the partial index, so expires_at alone is the useful key.
    """
    CREATE INDEX ix_offers_pending_expiry ON dispatch_offers (expires_at)
        WHERE status = 'PENDING'
    """,
    """
    CREATE INDEX ix_offers_pending_rider ON dispatch_offers (rider_id)
        WHERE status = 'PENDING'
    """,
    """
    CREATE TABLE payment_events (
        id varchar PRIMARY KEY,
        type varchar NOT NULL,
        order_id uuid NOT NULL REFERENCES orders(id),
        amount integer NOT NULL,
        result varchar NOT NULL,
        payload jsonb NOT NULL,
        received_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_payment_events_order ON payment_events (order_id)",
    "CREATE SEQUENCE order_events_id_seq",
    """
    CREATE TABLE order_events (
        id bigint NOT NULL DEFAULT nextval('order_events_id_seq'),
        created_at timestamptz NOT NULL DEFAULT now(),
        order_id uuid NOT NULL REFERENCES orders(id),
        type varchar NOT NULL,
        status varchar NOT NULL,
        actor varchar NOT NULL,
        data jsonb NOT NULL DEFAULT '{}',
        PRIMARY KEY (id, created_at)
    ) PARTITION BY RANGE (created_at)
    """,
    "ALTER SEQUENCE order_events_id_seq OWNED BY order_events.id",
    "CREATE INDEX ix_order_events_order ON order_events (order_id, id)",
    """
    CREATE FUNCTION order_events_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'order_events is append-only';
    END $$
    """,
    """
    CREATE TRIGGER trg_order_events_append_only BEFORE UPDATE OR DELETE ON order_events
        FOR EACH ROW EXECUTE FUNCTION order_events_append_only()
    """,
    """
    CREATE TABLE outbox_events (
        id bigserial PRIMARY KEY,
        stream varchar NOT NULL,
        type varchar NOT NULL,
        payload jsonb NOT NULL,
        headers jsonb NOT NULL DEFAULT '{}',
        attempts integer NOT NULL DEFAULT 0,
        created_at timestamptz NOT NULL DEFAULT now(),
        available_at timestamptz NOT NULL DEFAULT now(),
        claimed_until timestamptz,
        published_at timestamptz
    )
    """,
    """
    CREATE INDEX ix_outbox_unpublished ON outbox_events (available_at, id)
        WHERE published_at IS NULL
    """,
    """
    CREATE INDEX ix_outbox_published ON outbox_events (published_at)
        WHERE published_at IS NOT NULL
    """,
    """
    CREATE TABLE rider_location_history (
        stream_id varchar NOT NULL,
        created_at timestamptz NOT NULL,
        rider_id uuid NOT NULL,
        lat double precision NOT NULL,
        lng double precision NOT NULL,
        PRIMARY KEY (stream_id, created_at)
    ) PARTITION BY RANGE (created_at)
    """,
    "CREATE INDEX ix_rider_locations_rider ON rider_location_history (rider_id, created_at)",
    "CREATE TABLE order_events_default PARTITION OF order_events DEFAULT",
    """
    CREATE TABLE rider_location_history_default
        PARTITION OF rider_location_history DEFAULT
    """,
    # Creates the current month and `months_ahead` more; safe to call repeatedly.
    """
    CREATE FUNCTION ensure_month_partitions(parent text, months_ahead integer)
    RETURNS void LANGUAGE plpgsql AS $$
    DECLARE
        first_month timestamp := date_trunc('month', now() AT TIME ZONE 'UTC');
        lo timestamp;
        part text;
    BEGIN
        PERFORM pg_advisory_xact_lock(hashtext('ensure_month_partitions'));
        FOR i IN 0..months_ahead LOOP
            lo := first_month + make_interval(months => i);
            part := format('%s_%s', parent, to_char(lo, 'YYYYMM'));
            IF to_regclass(part) IS NULL THEN
                EXECUTE format(
                    'CREATE TABLE %I PARTITION OF %I FOR VALUES FROM (%L) TO (%L)',
                    part, parent,
                    to_char(lo, 'YYYY-MM-DD') || ' 00:00:00+00',
                    to_char(lo + interval '1 month', 'YYYY-MM-DD') || ' 00:00:00+00');
            END IF;
        END LOOP;
    END $$
    """,
    "SELECT ensure_month_partitions('order_events', 3)",
    "SELECT ensure_month_partitions('rider_location_history', 3)",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP FUNCTION ensure_month_partitions(text, integer)")
    for table in (
        "rider_location_history",
        "outbox_events",
        "order_events",
        "payment_events",
        "dispatch_offers",
        "order_items",
        "orders",
        "riders",
        "menu_items",
        "restaurants",
        "users",
    ):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION order_events_append_only()")
