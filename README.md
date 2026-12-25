# Tomato Live

Food ordering with live rider dispatch and tracking. FastAPI, PostgreSQL 16, Redis 7, React.

An order that becomes ready is always dispatched, even if Redis or a worker dies at the worst
moment, and it is never given to two riders.

![The control tower: 100 riders, live orders and zero double assignments](docs/control-tower.png)

## Run it

```bash
docker compose up --build -d --wait
docker compose run --rm simulator    # 100 riders deliver 200 orders in about 3 minutes
docker compose run --rm tests        # full test suite against real Postgres and Redis
docker compose run --rm simulator python scripts/check_contract.py    # the API contract, over HTTP
```

Open http://127.0.0.1:3000 for the dashboard, http://127.0.0.1:8000/docs for the API. Both are
published on loopback only, so nobody else on your network can reach the eval endpoints. Set
`API_PORT` and `VITE_API_URL` if 8000 is taken. The compose file uses development secrets.

## Try it

Pick who you are at the top right:

| | What you can do |
|---|---|
| **Customer** | Choose a restaurant, fill the basket, tap the map for the address, and follow the order |
| **Restaurant** | Accept orders and mark them ready |
| **Rider** | Go online, take an offer within 30 seconds, collect and deliver |
| **Operations** | Watch the whole city, test dispatch, check system health |

Order something and a demo helper plays the kitchen and the rider, so the food arrives in about 35
seconds. Take over the kitchen, or go online as the rider, to press those buttons yourself.

![Ordering: the menu and the basket](docs/order.png)

## A 90-second tour for judges

1. **[Control tower](http://127.0.0.1:3000/#tower).** Start the simulator and watch riders move while
   orders flow. Green riders are free, amber ones are on delivery, and a purple ring means two
   orders on one trip.
2. **[Dispatch lab](http://127.0.0.1:3000/#lab).** Fire the 20-rider race: one 200, nineteen 409. Then
   create a test order and let its offer run out, or press "Simulate late accept", and the next
   three riders are asked.
3. **[Live tracking](http://127.0.0.1:3000/#track).** Pick an order to follow its rider and arrival
   time. Ask "Why is it late?" and open the tool calls to see the data behind the answer.

Without the simulator, "Bring 9 demo riders online" moves riders from the browser tab.

![The dispatch lab: a late accept refused, and one winner out of twenty](docs/dispatch-lab.png)

## Three design questions

**How do you prevent a double assignment?** Accepting locks the order row, then the rider, then the
offer, always in that order, and checks everything again under the locks: order still unassigned,
offer still pending and unexpired, rider below capacity. Twenty simultaneous accepts queue on the
order row; the first commits and the rest see `rider_id` set and get 409. A partial unique index
on accepted offers per order would reject a second one even if that code were wrong.

**What if a rider accepts after the 30 seconds?** They get 409 `OFFER_EXPIRED`. Expiry is judged by
the database clock, read after the locks are held, so a request that waited in line cannot slip
through. The reaper expires offers every second, and the same transaction queues the next round.
If the accept and the reaper collide, whichever takes the lock first decides.

**How do location writes scale past 50k orders a day?** Pings never touch Postgres. Each one updates
Redis (geo index, a 60-second liveness key, pub/sub), and one flusher writes breadcrumbs to a
partitioned table in batches. 5,000 riders pinging every 4 seconds is 1,250 small Redis writes per
second. API processes are stateless and share one pub/sub connection each, so they scale out.

## Evaluation checklist proof

| ID | Requirement | Result |
|---|---|---|
| **M1** | Auth and roles (customer, restaurant, rider, admin JWT), validation, consistent error format | PASS |
| **M2** | Order state machine (`PLACED → ACCEPTED → READY → PICKED_UP → DELIVERED`), cancellation rules, idempotent creation | PASS |
| **M3** | Rider locations (Redis GEO, 5 s pings, 60 s TTL auto-offline) | PASS |
| **M4** | Async dispatch, nearest rider, 30 s timeout (`409 OFFER_EXPIRED`), zero double assignment, capacity enforced | PASS |
| **M5** | Live tracking via SSE (`GET /api/orders/:id/track`) with real-time `eta_seconds` | PASS |
| **M6** | Signed payment webhook (HMAC-SHA256), forged/expired `401`, replay `200`, accept gated on payment | PASS |
| **M7** | Grounded AI support (`POST /api/support/ask`) via real DB tool calls, delay reason classification | PASS |
| **G1** | Integration tests for dispatch races (20 concurrent riders: 1 wins, 19 get `409`) | PASS |
| **G2** | Simulator: 200 orders, 100 moving riders (200/200 delivered in 192 s, 0 double assignments, 0 capacity violations) | PASS |
| **Bonus 1** | 2-order route batching (127 batched second orders in the simulator run) | PASS |
| **Bonus 2** | Surge-aware assignment | PASS |
| **Bonus 3** | Sliding-window rate limiting (`429` and `Retry-After`) | PASS |

### Benchmark results (Docker, local laptop)

- **Suite:** 187 tests and 42 HTTP contract checks passing
- **Scale:** 200 orders, 100 moving riders, **200/200 delivered in 192 s**
- **Correctness:** **0** double assignments, **0** capacity violations
- **Latency:**
  - `READY` to offer seen by a rider: **p50 70 ms, p95 116 ms, p99 126 ms**
  - `READY` to assigned: **p50 95 ms, p95 141 ms, p99 161 ms**

## What was asked, and where it is checked

| Requirement | Where | Checked by |
|---|---|---|
| Orders, idempotency keys, state machine | `app/services/orders.py` | `test_state_machine.py`, `test_api.py` |
| Signed, replay-safe payment webhook | `app/services/payments.py` | `test_payments.py` |
| Dispatch, 30 s offers, one winner | `app/services/dispatch.py` | `test_dispatch_races.py`, the lab |
| Recovery from crashes and outages | `app/workers/` | `test_outbox_recovery.py`, `test_workers.py` |
| Location and live tracking over SSE | `app/services/locations.py`, `app/sse.py` | `test_sse.py` |
| Support grounded in records | `app/services/support.py` | `test_support.py`, `test_overview.py` |
| Bonus: batching | `app/geo.py`, `app/services/dispatch.py` | `test_batching_and_surge.py` |
| Bonus: surge | `app/services/surge.py` | `test_batching_and_surge.py` |
| Bonus: rate limiting | `app/ratelimit.py` | `test_api.py` |

## How it works

```mermaid
flowchart LR
    client([Clients]) --> api[API and SSE]
    web[Dashboard] -->|REST and SSE| api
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
search radius grows from 3 to 6 to 10 km with each unanswered round, and starts wider under surge.
Riders who declined are not asked again. When a rider reaches capacity, their other offers lapse at
once. With no riders around, it retries with a growing delay of up to 30 seconds.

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
| `GET /api/orders/{id}/track` (SSE: `snapshot`, `status`, `location`, `end`) | people on the order |
| `POST /api/orders/{id}/status`, `POST /{id}/cancel` | depends on the state |
| `POST /api/riders/{id}/location`, `PATCH /{id}/availability` | that rider |
| `GET /api/riders/{id}/offers` (`{"offers": [{"offer_id", "order_id", ...}]}`), `/offers/stream` (SSE) | that rider |
| `POST /api/riders/{id}/offers/{offer_id}/accept`, `/decline` | that rider |
| `POST /api/payments/webhook` | signed by the provider |
| `POST /api/support/ask` | people on the order |
| `GET /api/ops/overview`, `/api/ops/stream` (SSE) | admin |
| `GET /` | anyone; links to the docs, readiness and metrics |
| `POST /api/eval/actors`, new accounts on every call (optional `{"riders", "restaurants", "customers", "near": {"lat", "lng"}, "rider_capacity"}`) | only with `EVAL_ENABLED=true` |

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

## Dashboard

`web/` is React, TypeScript, Tailwind and Leaflet, served by an unprivileged nginx. The API address is
fixed at build time (`VITE_API_URL`, by default `http://127.0.0.1:8000`). With `EVAL_ENABLED=true` it signs itself in with
the test accounts. Otherwise people sign in or create an account and see only the pages for their
role. No payment provider is connected, so those orders wait until one calls the webhook.

```bash
cd web && npm ci && npm run dev    # http://localhost:3000, against the API on port 8000
npm test && npm run build
```

Map tiles come from OpenStreetMap's public server, which is fine for a demo. For real
traffic, set `MAP_TILE_URL` to your provider's URL template and rebuild `web`.

## Deploy for grading

[`render.yaml`](render.yaml) sets up everything on [Render](https://render.com): the API with its
workers in one container, Postgres, Redis and the dashboard.

1. Open https://render.com/deploy?repo=https://github.com/RudraBhungaliya/Tomato-live and apply it.
2. Check the live API, with its URL from the Render dashboard:

   ```bash
   docker compose run --rm --no-deps -e BASE_URL=https://YOUR-API.onrender.com simulator python scripts/check_contract.py
   ```

Migrations run at every start and `JWT_SECRET` is generated. On the free plan the API sleeps after
15 idle minutes and needs about a minute to wake; choose a paid plan for it while it is being judged.
Anyone with the URL can get an admin token, so delete the deployment afterwards. A private
repository also needs [Render's GitHub App](https://github.com/apps/render).

On another host, run `sh start.sh` with `WORKERS_IN_API=true`, `APP_ENV=grading`,
`EVAL_ENABLED=true`, `DATABASE_URL`, `REDIS_URL`, `WEBHOOK_SECRET` and a random `JWT_SECRET`.

## Production

Set `APP_ENV=production`. The process then refuses to start with the development JWT secret, the
test webhook secret, `EVAL_ENABLED=true`, or a wildcard CORS origin. `.env.example` and
`app/config.py` list all settings.

- **Image:** `docker build .` builds the `runtime` stage, without the tests and tools of the local image.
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
| `double_assignments` > 0 | must never happen |
| `dispatch_latency_seconds` p99 | time from READY to first offer |

## Tests

`pytest` needs Postgres and Redis; see `tests/conftest.py` for `TEST_DATABASE_URL` and
`TEST_REDIS_URL`. The suite covers 25 riders racing for one order, accepts racing the reaper,
outages at each step, and real worker and server processes stopping on SIGTERM.

500k orders a day is about 6 per second on average, with peaks several times that. The
benchmark above is short and is not a capacity test, so load test on your own infrastructure before relying on it.

## Not included

- Refunds are flagged (`payment_status = REFUND_DUE`) but not sent to a payment provider.
- No refresh tokens or token revocation. Tokens last 12 hours.
- No read replica routing; every query goes to the primary.
- Partitions are created automatically, but dropping old ones is left to you.
- A rider cannot hand back an accepted order; an admin has to cancel it.

## Contributors

- [Rudra Bhungaliya](https://github.com/RudraBhungaliya)
- [Claude](https://github.com/claude), co-author, through [Claude Code](https://claude.com/claude-code)
