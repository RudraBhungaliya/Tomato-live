# Tomato Live

Food ordering backend with live rider dispatch and tracking. FastAPI, PostgreSQL 16, Redis 7.

An order that becomes ready is always dispatched, even if Redis or a worker dies at the worst
moment, and it is never given to two riders.

## Run it

```bash
docker compose up --build            # http://localhost:8000/docs
docker compose run --rm tests        # full test suite against real Postgres and Redis
docker compose run --rm simulator    # 200 orders, 100 moving riders
```

Set `API_PORT` if 8000 is taken. The compose file uses development secrets.

## How it works

```mermaid
flowchart LR
    client([Clients]) --> api[API and SSE]
    provider([Payment provider]) --> api
    api -->|order and outbox row, one transaction| pg[(PostgreSQL)]
    api <-->|positions, pub/sub, rate limits| redis[(Redis)]
    relay[outbox_relay] -->|claim and mark| pg
    relay -->|XADD stream:dispatch| redis
    redis -->|consumer group| worker[dispatch_worker]
    worker -->|offers| pg
    reaper[offer_reaper] -->|expire, rescue| pg
    redis -->|breadcrumbs| flusher[location_flusher]
    flusher --> pg
```

| Process | Command | Job |
|---|---|---|
| API | `uvicorn app.main:app` | HTTP and server-sent events. Stateless. |
| Outbox relay | `python -m app.workers.outbox_relay` | Publishes `outbox_events` to `stream:dispatch` |
| Dispatch worker | `python -m app.workers.dispatch_worker` | Offers orders to nearby riders; retries; dead letters |
| Offer reaper | `python -m app.workers.offer_reaper` | Expires offers every second; rescues stuck orders |
| Location flusher | `python -m app.workers.location_flusher` | Breadcrumbs to Postgres; creates partitions; purges the outbox |

All of them use the same image, and all but the flusher can run as many replicas as you like.
Run one flusher.

### Order lifecycle

`PLACED → ACCEPTED → (PREPARING) → READY → PICKED_UP → DELIVERED`, or `CANCELLED` before pickup.
`app/state_machine.py` lists who may do what. Payment and assignment are separate facts
(`payment_status`, `rider_id`): an unpaid order cannot be accepted, and an order without a rider
cannot be picked up.

### Dispatch

Each round offers the order to the 3 nearest riders for 30 seconds. The first to accept wins. The
search radius grows from 3 to 6 to 10 km with each unanswered round, and starts wider under surge. Riders who declined are not
asked again. When a rider reaches capacity, their other offers lapse at once. With no riders around, it retries with a growing delay of up to 30 seconds.

**Batching.** A rider carrying one order is offered a second only if its pickup or drop-off is within
2 km of their current route. Such orders have `is_batched` and `batch_order_id` set.

**Surge.** Every 2 seconds: orders waiting for a rider / online riders, clamped to 1.0-2.0. It is
stamped on new orders as `surge_multiplier` and widens the search. It never changes `total`.

### What happens when things fail

| Failure | Result |
|---|---|
| Redis is down when an order becomes READY | The outbox row waits in Postgres; the relay retries |
| Relay dies between publishing and marking | The row is published again; the second job finds the offers and stops |
| Dispatch worker dies mid-job | Another worker claims the message after 10 s |
| A job keeps failing | 5 retries with exponential backoff and jitter, then `stream:dispatch:dlq` |
| Redis loses all its data | The reaper re-dispatches READY orders that are past their deadline |
| Many riders accept at once | Row locks pick one winner, the rest get 409. A unique index backs this up |
| Rider accepts too late | 409 `OFFER_EXPIRED`, judged by the clock after the lock is held |
| Webhook is forged, replayed or stale | 401, or `duplicate` with no effect |
| `POST /api/orders` is sent twice | Same `Idempotency-Key`, same order; a different body gives 422 |
| Pub/sub message is lost | SSE streams re-read Postgres on each heartbeat |
| API pod is stopped | Streams get `server_shutdown` and reconnect with `Last-Event-ID` |

Two rules keep the locking simple. Locks are always taken in the order orders, riders,
dispatch_offers. And no transaction stays open across a call to Redis or the LLM: notifications
are queued during the transaction and sent after it commits (`app/db.py`).

## API

Interactive docs are at `/docs`. The main endpoints:

| Endpoint | Who |
|---|---|
| `POST /api/auth/register`, `/login` | anyone |
| `GET /api/restaurants`, `/{id}` | anyone |
| `POST /api/restaurants` | admin |
| `POST /api/orders` (optional `Idempotency-Key`) | customer |
| `GET /api/orders`, `/{id}`, `/{id}/timeline` | people on the order |
| `GET /api/orders/{id}/track` (SSE) | people on the order |
| `POST /api/orders/{id}/status`, `POST /{id}/cancel` | depends on the state |
| `POST /api/riders/{id}/location`, `PATCH /{id}/availability` | that rider |
| `GET /api/riders/{id}/offers`, `/offers/stream` (SSE) | that rider |
| `POST /api/riders/{id}/offers/{offer_id}/accept`, `/decline` | that rider |
| `POST /api/payments/webhook` | signed by the provider |
| `POST /api/support/ask` | people on the order |
| `GET /api/ops/overview`, `/api/ops/stream` (SSE) | admin |
| `POST /api/eval/actors?riders=N` | only with `EVAL_ENABLED=true` |

Amounts, including `total`, are integers in paise. Every error looks like this:

```json
{"error": {"code": "OFFER_EXPIRED", "message": "...", "details": {}, "request_id": "..."}}
```

`EventSource` cannot set headers, so the SSE endpoints also take `?access_token=`. The
application never logs query strings; make sure your load balancer does not either.

### Payment webhook

```
X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>." + raw body>
```

```json
{"id": "evt_1", "type": "payment.succeeded", "data": {"order_id": "...", "amount": 29900}}
```

Timestamps more than 5 minutes off are rejected. `payment.failed` is the other type. To rotate
the secret without downtime, have the provider send one `v1` per secret.

### Support answers

`/api/support/ask` runs three read-only tools (`get_order_snapshot`, `get_dispatch_history`,
`classify_delay_reason`) and answers from their output, which it returns as `facts_snapshot`.
The delay reason is always decided by code. By default the wording is too. With
`SUPPORT_LLM_ENABLED=true` and an `ANTHROPIC_API_KEY`, Claude writes the wording from the same
facts, and the rules take over if it fails. No names or addresses are sent. The default model,
`claude-opus-5-6`, requires 30-day data retention; set `SUPPORT_LLM_MODEL` to use another.

## Production

Set `APP_ENV=production`. The process then refuses to start with the development JWT secret, the
test webhook secret, `EVAL_ENABLED=true`, or a wildcard CORS origin. `.env.example` and
`app/config.py` list all settings.

- **Migrations:** run `alembic upgrade head` as a job before each deploy. Nothing creates tables at startup.
- **First admin:** `ADMIN_PASSWORD=... python -m app.cli create-admin you@example.com`
- **Load balancer:** route `/api/payments/webhook` and the SSE paths to their own API pools if you
  want them isolated; it is the same image. Set the idle timeout above 15 s for SSE. Block
  `/metrics` from outside. Set `FORWARDED_ALLOW_IPS` to the balancer's addresses, otherwise all
  anonymous clients share one rate limit.
- **Shutdown:** allow 30 seconds. Workers finish the job in hand.
- **Redis:** one primary with replicas and failover, append-only file on, `noeviction`. Redis
  Cluster is not supported, because some operations touch several keys.
- **PgBouncer:** set `DB_PGBOUNCER=true` for transaction pooling, and set `lock_timeout` and
  `statement_timeout` on the database role, since they cannot be passed per connection.

Probes: `/health/live` (process is up) and `/health/ready` (Postgres and Redis reachable, not
shutting down). Workers use `python -m app.workers.healthcheck`.

### Watching it

Logs are JSON with a `request_id` that follows a request into the outbox, the stream and the
worker. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to export traces along the same path. The API serves
metrics on `/metrics`, workers on port 9100. Worth alerting on:

| Metric | Meaning |
|---|---|
| `outbox_oldest_due_seconds` > 10 | relay or Redis is down |
| `redis_stream_lag` growing | add dispatch workers |
| `dispatch_dlq_size` > 0 | look at `python -m app.cli dlq-list`, fix, then `dlq-replay` |
| `dispatch_watchdog_total` rising | jobs are being lost |
| `dispatch_latency_seconds` p99 | time from READY to first offer |

## Tests

`pytest` needs Postgres and Redis; see `tests/conftest.py` for `TEST_DATABASE_URL` and
`TEST_REDIS_URL`. The suite covers 25 riders racing for one order, accepts racing the reaper,
outages at each step, and real worker and server processes stopping on SIGTERM.

One simulator run on an Apple Silicon laptop, one process of each kind, no containers, 200 orders
arriving at 10 per second and 100 moving riders:

| | p50 | p95 | p99 |
|---|---|---|---|
| READY to offer seen by a rider | 59 ms | 108 ms | 113 ms |
| READY to assigned | 79 ms | 137 ms | 147 ms |

500k orders a day is about 6 per second on average, with peaks several times that. The run above
is short and is not a capacity test, so load test on your own infrastructure before relying on it.

## Not included

- Refunds are flagged (`payment_status = REFUND_DUE`) but not sent to a payment provider.
- No refresh tokens or token revocation. Tokens last 12 hours.
- No read replica routing; every query goes to the primary.
- Partitions are created automatically, but dropping old ones is left to you.
- A rider cannot hand back an accepted order; an admin has to cancel it.
