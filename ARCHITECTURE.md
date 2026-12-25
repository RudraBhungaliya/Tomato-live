# Tomato Live — Architecture

Tomato Live is a real-time food ordering, rider dispatch, and live tracking backend built on **FastAPI**, **PostgreSQL 16**, **Redis 7**, and **React/Leaflet**.

Its core reliability invariant is simple: **every order that reaches `READY` is dispatched even across Redis outages or worker crashes, and no order can ever be assigned to two riders.**

---

## System Architecture

```text
+-----------------------+        +---------------------------+
|  React / Leaflet UI   |        |  External Clients /       |
|  (Dashboard, nginx)   |        |  Payment Provider (HMAC)  |
+-----------+-----------+        +-------------+-------------+
            | REST + SSE                       | REST + Webhook
            v                                  v
+------------------------------------------------------------+
|                 Stateless FastAPI Pods                     |
|  - Auth (JWT), Orders, Riders, Support, Ops, Eval hooks    |
|  - SSE Hub (1 Redis Pub/Sub conn/pod -> fan-out to streams)|
|  - Sliding-window rate limiting (Redis Lua script)         |
+-------------+------------------------------+---------------+
              | SQL (asyncpg,                | GEOADD/GEOSEARCH, 60s TTL,
              | FOR NO KEY UPDATE)           | Pub/Sub, Streams, Surge
              v                              v
+-----------------------------+  +---------------------------+
|       PostgreSQL 16         |  |          Redis 7          |
|  (Primary, source of truth) |  |  (noeviction + AOF)       |
|  - Core domain tables       |  |  - riders:geo (GEO)       |
|  - order_events (append)    |  |  - rider:alive:<id> (60s) |
|  - outbox_events            |  |  - stream:dispatch        |
|  - rider_location_history   |  |  - dispatch:retry (ZSET)  |
|  (monthly partitions)       |  |  - stream:dispatch:dlq    |
+------+-----------+----------+  |  - stream:locations       |
       |           ^             |  - order/rider Pub/Sub    |
       |           |             +-----+----------+----------+
       | claim     | expire,           ^          | XREADGROUP
       | & mark    | rescue,           | XADD     | + XAUTOCLAIM
       v           | flush             |          v
+------+------+  +-+-------------+  +--+---------------+  +------------------+
|outbox_relay |  | offer_reaper  |  | dispatch_worker  |  | location_flusher |
|polls 100 ms |  |expires (1 s), |  |consumer group:   |  |batches Redis     |
|SKIP LOCKED  |  |surge (2 s),   |  |dispatchers,      |  |breadcrumbs into  |
|short lease  |  |watchdog (10 s)|  |5 retries -> DLQ  |  |Postgres (15 s)   |
|-> XADD      |  |race_audit(30s)|  |idempotent offers |  |+ partitions/purge|
+-------------+  +---------------+  +------------------+  +------------------+
```

### Process Responsibilities

| Process | Entrypoint | Scaling | Role |
|---|---|---|---|
| **API & SSE** | `uvicorn app.main:app` | Horizontal (stateless) | HTTP endpoints, HMAC webhook verification, grounded support, SSE fan-out via one shared Pub/Sub connection per pod |
| **Outbox Relay** | `python -m app.workers.outbox_relay` | Horizontal (`SKIP LOCKED`) | Claims unpublished `outbox_events` with a 30 s lease, publishes to `stream:dispatch`, marks `published_at` |
| **Dispatch Worker** | `python -m app.workers.dispatch_worker` | Horizontal (consumer group) | Consumes `stream:dispatch`, queries Redis GEO + liveness, creates up to 3 offers/round, retries via `dispatch:retry` with exponential backoff + jitter, dead-letters to `stream:dispatch:dlq` after 5 retries |
| **Offer Reaper** | `python -m app.workers.offer_reaper` | Horizontal (`SKIP LOCKED`) | Expires overdue offers every 1 s and queues the next round; refreshes `surge:city` every 2 s; runs the stuck-order watchdog every 10 s; audits double assignments every 30 s |
| **Location Flusher** | `python -m app.workers.location_flusher` | Single replica | Flushes `stream:locations` breadcrumbs to partitioned `rider_location_history`, ensures upcoming monthly partitions, purges published outbox rows older than 7 days |

> **Single-container grading mode:** Setting `WORKERS_IN_API=true` runs all four workers as supervised background tasks inside the single API process (used by `render.yaml`). In multi-replica deployments, run each worker as its own service.

### Order & Dispatch Flow

1. **Order placement (`POST /api/orders`)** validates items and writes `orders`, `order_items`, and `order_events` in one transaction with optional `Idempotency-Key` deduplication.
2. **Payment confirmation (`POST /api/payments/webhook`)** verifies `X-Signature` (HMAC-SHA256 + 5-minute replay window), deduplicates by `payment_events.id`, and marks `payment_status = 'PAID'`.
3. **Kitchen transitions (`POST /api/orders/:id/status`)** enforce `app/state_machine.py` (`PLACED → ACCEPTED → (PREPARING) → READY → PICKED_UP → DELIVERED`, or `CANCELLED` before pickup). Moving to `READY` inserts a `dispatch.requested` row into `outbox_events` in the **same transaction**.
4. **Async dispatch:** `outbox_relay` publishes to `stream:dispatch`; `dispatch_worker` finds nearest live riders (`GEOSEARCH` + `MGET` 60 s heartbeats, radius 3 → 6 → 10 km widened by surge and round) and inserts up to 3 `PENDING` rows in `dispatch_offers` with a 30 s TTL.
5. **Acceptance:** `accept_offer` locks `orders → riders → dispatch_offers`, checks invariants against `clock_timestamp()`, assigns the order, increments `riders.active_orders`, supersedes competing offers, and lapses the rider's other open offers if they hit capacity.
6. **Live notifications:** Services queue Pub/Sub messages on `session.info["notify"]` and publish only **after** the DB transaction commits (`app/db.py`), so no transaction is ever held open across Redis I/O.

---

## Data Model

Schema lives in `migrations/versions/0001_initial.py` and `migrations/versions/0002_lifecycle_surge_batching.py` (mapped in `app/models.py`).

### Core Tables

| Table | Purpose | Notable Columns |
|---|---|---|
| `users` | Accounts and roles (`CUSTOMER`, `RESTAURANT`, `RIDER`, `ADMIN`) | `id`, `email`, `password_hash` (scrypt), `role` |
| `restaurants` | Kitchen locations & ownership (`menu_items` holds dish pricing in paise) | `id`, `owner_id`, `lat`, `lng`, `is_open` |
| `riders` | Rider availability and active delivery load | `id` (FK `users.id`), `online`, `active_orders`, `capacity` (default `2`) |
| `orders` | Order lifecycle, payment state, assignment, surge, batching | `status`, `payment_status`, `total` (paise), `rider_id`, `surge_multiplier` (1.0–2.0), `batch_order_id`, `idempotency_key`, `request_hash`, `dispatch_round`, `dispatch_deadline_at`, `ready_at`, `assigned_at` |
| `dispatch_offers` | Per-round rider offers with 30 s expiry | `order_id`, `rider_id`, `round`, `status`, `distance_m`, `expires_at`, `responded_at`, `batch_order_id` |
| `payment_events` | Exactly-once webhook deduplication ledger | `id` (provider event ID, PK), `type`, `order_id`, `amount`, `result`, `payload` (JSONB) |
| `order_events` | Append-only audit log (trigger blocks `UPDATE`/`DELETE`), monthly range partitions | `id`, `created_at` (partition key), `order_id`, `type`, `status`, `actor`, `data` (JSONB) |
| `outbox_events` | Transactional outbox for reliable dispatch enqueue | `id`, `stream`, `type`, `payload`, `headers` (trace + `request_id`), `attempts`, `available_at`, `claimed_until`, `published_at` |
| `rider_location_history` | Batched GPS breadcrumbs, monthly range partitions | `stream_id`, `created_at` (partition key), `rider_id`, `lat`, `lng` |

*(Supporting tables: `menu_items`, `order_items`.)*

### Key Constraints & Invariants

| Constraint / Index | Table | Guarantee |
|---|---|---|
| `CHECK (active_orders >= 0 AND active_orders <= capacity)` (`ck_riders_active_within_capacity`) | `riders` | Prevents negative load or exceeding rider capacity at the DB layer |
| `UNIQUE INDEX uq_one_accepted_offer_per_order ON (order_id) WHERE status = 'ACCEPTED'` | `dispatch_offers` | Guarantees at most one winning rider per order even if application locking were bypassed |
| `UNIQUE (order_id, rider_id, round)` (`uq_offer_order_rider_round`) | `dispatch_offers` | Prevents duplicate offers to the same rider within a dispatch round |
| `UNIQUE (customer_id, idempotency_key)` (`uq_orders_customer_idempotency`) | `orders` | Makes concurrent retries of `POST /api/orders` with the same `Idempotency-Key` store one row |
| `CHECK (status NOT IN ('PICKED_UP','DELIVERED') OR rider_id IS NOT NULL)` (`ck_orders_moving_has_rider`) | `orders` | Prevents in-transit or delivered orders without an assigned rider |
| `CHECK (surge_multiplier BETWEEN 1 AND 2)` | `orders` | Bounds recorded surge multiplier |
| `trg_order_events_append_only` | `order_events` | Enforces immutable event log for SSE replay and support grounding |
| `PRIMARY KEY (id)` | `payment_events` | Makes replayed payment webhooks idempotent via `ON CONFLICT DO NOTHING` |

### Index Strategy

- **Hot partial indexes** keep worker polls O(due rows) rather than scanning history:
  - `ix_outbox_unpublished` on `outbox_events (available_at, id) WHERE published_at IS NULL`
  - `ix_offers_pending_expiry` on `dispatch_offers (expires_at) WHERE status = 'PENDING'`
  - `ix_offers_pending_rider` on `dispatch_offers (rider_id) WHERE status = 'PENDING'`
  - `ix_orders_dispatch_deadline` on `orders (dispatch_deadline_at) WHERE status = 'READY'`
  - `ix_outbox_published` on `outbox_events (published_at) WHERE published_at IS NOT NULL` (fast retention cleanup)
- **Access-path indexes:** `ix_orders_status_created`, `ix_orders_customer_created`, `ix_orders_restaurant_created`, `ix_orders_rider_created`, `ix_order_items_order`, `ix_order_events_order (order_id, id)`, `ix_payment_events_order`, `ix_rider_locations_rider (rider_id, created_at)`, and case-insensitive `uq_users_email`.
- **Partition pruning:** `order_events` and `rider_location_history` are range-partitioned by month on `created_at`. SSE/timeline queries include `created_at >= order.created_at` so Postgres skips older partitions.

---

## Live Tracking Events

`GET /api/orders/:id/track` is a Server-Sent Events stream for the order's participants and admins. Send the JWT as a bearer token, or as `?access_token=` from a browser `EventSource`.

| Event | `id` | `data` |
|---|---|---|
| `snapshot` | yes | The whole order, as in `GET /api/orders/:id`. First event of a new stream; not sent when resuming. |
| `status` | yes | One order event: `id`, `type`, `status`, `actor`, `data`, `created_at`. `type` says what happened, so `status` can repeat (an accepted offer leaves the order `READY`). |
| `location` | no | `rider_id`, `lat`, `lng`, `speed_kmh`, `distance_km`, `eta_seconds`, and `at` (Unix time) on live pings. Starts once a rider is assigned. |
| `end` | no | `{"status": "DELIVERED"}` or `{"status": "CANCELLED"}`, then the stream closes. |
| `server_shutdown` | no | `{}`, with a `retry` hint. Sent on a deploy or when the token expires; reconnect to continue. |

```text
id: 9535
event: status
data: {"id": 9535, "type": "OFFER_ACCEPTED", "status": "READY", "actor": "RIDER", "data": {"rider_id": "...", "rider_name": "..."}, "created_at": "2026-12-25T16:28:17.988868Z"}

event: location
data: {"rider_id": "...", "lat": 23.021, "lng": 72.571, "at": 1798216099.03, "speed_kmh": 25.0, "distance_km": 1.66, "eta_seconds": 239}
```

- **Resuming:** `Last-Event-ID` replays every `status` event after that id. Positions are not replayed; the last known one is sent instead.
- **ETA:** via the restaurant until pickup, then straight to the customer. `distance_km` and `eta_seconds` are `null` after pickup if the order has no delivery coordinates.
- **Keep-alive:** a `: keep-alive` comment after 15 quiet seconds.
- **Visibility:** customers and riders do not receive dispatch internals such as `OFFER_SENT`.

---

## Payment Webhook Security

`POST /api/payments/webhook` takes no JWT; the signature is the authentication.

```text
X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(WEBHOOK_SECRET, "<t>." + raw body)>
```

1. The HMAC is computed over the **raw bytes**, before any JSON parsing, and compared in constant time. A mismatch is `401 INVALID_SIGNATURE`.
2. A correctly signed timestamp more than 5 minutes from server time is `401 STALE_SIGNATURE`.
3. Only then is the body validated and applied, with the order row locked.

The header may carry several `v1` values, so a provider can sign with the old and new secret during a rotation.

| Response | Meaning | Provider should |
|---|---|---|
| `200`, `result: applied` / `failed` | Payment status updated | Stop |
| `200`, `result: duplicate` | This event `id` was already processed; nothing changed | Stop |
| `200`, `result: ignored` / `refund_due` / `amount_mismatch` | Recorded, but the order is not marked paid | Stop |
| `401` | Bad or stale signature | Sign again with a fresh `t` |
| `404` | Unknown order; nothing recorded | Retry with the same event `id` |
| `422` | Malformed body | Fix the payload |
| `429` / `5xx` | Temporary | Retry with the same event `id` |

Retries are safe because `payment_events.id` is the primary key and is written in the same transaction as the payment status. Every retry needs a current timestamp, but must keep its event `id`.

---

## Dispatch Invariants

| Invariant | Enforced by | Otherwise |
|---|---|---|
| **An offer lasts 30 s** (`OFFER_TTL_SECONDS`) | `expires_at` compared with the database's `clock_timestamp()` after the locks are held; the reaper expires leftovers every second | `409 OFFER_EXPIRED`, and the next round starts |
| **One rider per order** | Row lock on the order, plus the unique index `uq_one_accepted_offer_per_order` | `409 ORDER_ALREADY_ASSIGNED` |
| **No rider above `capacity`** (default 2) | Open offers count against capacity when choosing riders; accepting checks again under the rider lock, backed by `ck_riders_active_within_capacity` | `409 RIDER_AT_CAPACITY` |
| **A second order must be on the way** | Its pickup or drop-off is within 2 km of the rider's current route | The rider is not asked |
| **A `READY` order is never forgotten** | Outbox row written with the status change; the watchdog re-queues orders past their deadline | Dispatched again |

Accepting the same offer twice is safe: the winner's retry returns the assigned order. `tests/test_dispatch_races.py` and `tests/test_outbox_recovery.py` cover these rules.

---

## Key Engineering Trade-offs

| Decision | Chosen Approach | Alternative Considered | Why |
|---|---|---|---|
| **Dispatch enqueue** | Transactional Outbox (`outbox_events`) + Redis Streams | Direct `XADD` / enqueue inside the HTTP handler | Eliminates the dual-write gap: if Redis is down when an order becomes `READY`, the outbox row commits safely with the status change and `outbox_relay` delivers it on recovery. Trade-off is a ~100 ms relay poll hop. |
| **Concurrency control** | PostgreSQL row locks (`FOR NO KEY UPDATE`) in strict `orders → riders → dispatch_offers` order + partial unique index | Redis distributed locks (Redlock) only | Postgres is already the source of truth for orders and offers; locking in one transaction makes state checks, assignment, and capacity updates atomic without clock-drift or lease-expiry split-brain. `FOR NO KEY UPDATE` avoids blocking foreign-key inserts. |
| **Rider locations** | Redis `GEOADD`/`GEOSEARCH` + 60 s `SETEX` heartbeats + async batched flush to Postgres | Direct `UPDATE riders` / `INSERT` in Postgres per ping | Keeps high-frequency location pings off the primary DB. Missing heartbeat keys automatically exclude offline riders without a cleanup cron. Trade-off: breadcrumb durability lags by up to `location_flush_seconds` (15 s). |
| **Live tracking transport** | Server-Sent Events (SSE) with `Last-Event-ID` + one Redis Pub/Sub conn/pod | WebSockets | Live tracking and offer feeds are server→client; SSE works cleanly over standard HTTP/1.1 & HTTP/2, supports built-in reconnect via `Last-Event-ID`, and uses Pub/Sub only as wake-ups so missed messages self-heal on the 15 s heartbeat re-read from Postgres. |
| **2-order batching & surge** | Geometry-based route batching (≤ 2 km from active leg, `capacity = 2`) + city-wide surge widening search radius (never mutating order `total`) | Always-single-order dispatch / dynamic price surcharging | Increases throughput under load (127 batched second orders in the 200-order simulator run) without breaking customer price predictability or violating `capacity`. Batch eligibility is re-verified under lock at accept time. |

---

## Walkthrough FAQ

### 1. How do you prevent double assignment?
`accept_offer` (`app/services/dispatch.py`) always locks rows in the strict order **`orders → riders → dispatch_offers`** using `FOR NO KEY UPDATE`, then re-validates every invariant under lock: order is still `READY` and `rider_id IS NULL`, offer is still `PENDING` and unexpired, and `rider.active_orders < rider.capacity`. Twenty concurrent accepts serialize on the order row — the first commits and the remaining 19 see `rider_id` set and receive `409 ORDER_ALREADY_ASSIGNED`. As a defense-in-depth backstop, the partial unique index `uq_one_accepted_offer_per_order` makes two `ACCEPTED` offers for the same order physically impossible in PostgreSQL.

### 2. What happens on a late accept after the 30-second timeout?
The endpoint returns `409 OFFER_EXPIRED`. Inside `accept_offer`, expiry is checked against **`SELECT clock_timestamp()` *after* the locks are acquired** — never `now()` (which is frozen at transaction start) and never application wall time — so a request that waited behind lock contention cannot slip past the deadline. Independently, `offer_reaper` sweeps expired offers every 1 s, marks them `EXPIRED`, and enqueues the next dispatch round in the same transaction. If an accept and the reaper collide on the same order, whichever acquires the order lock first decides cleanly.

### 3. How does location write scaling work at 50k+ orders/day?
Location pings (`POST /api/riders/:id/location`) **never write to PostgreSQL**. Each ping executes a Redis pipeline updating `riders:geo` (`GEOADD`), `rider:alive:<id>` (60 s TTL), `riders:seen` (sorted set), and `stream:locations` (`XADD` with approximate `MAXLEN`), then publishes a live update to `rider:<id>:location`. A single `location_flusher` drains `stream:locations` in batches of up to 2,000 rows into partitioned `rider_location_history` every 15 s (idempotent on `stream_id`). At 5,000 riders pinging every 4 s, that is ~1,250 tiny Redis writes/s and zero hot-row contention in Postgres, while stateless API pods share one Redis Pub/Sub connection each for SSE fan-out.
