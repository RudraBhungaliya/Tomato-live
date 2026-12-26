# Tomato Live

Real-time food ordering, async rider dispatch, and live tracking built with **FastAPI**, **PostgreSQL 16**, **Redis 7**, and **React/Leaflet**.

Every order that reaches `READY` is guaranteed to be dispatched — even if Redis or a worker dies mid-flight — and no order is ever assigned to two riders. See [ARCHITECTURE.md](ARCHITECTURE.md) for the system diagram, data model, trade-offs, and walkthrough FAQ.

![The control tower: riders and orders live on the map, with zero double assignments](docs/control-tower.png)

## Links

| Surface | Local URL | Live (Render) |
|---|---|---|
| **Dashboard UI** | http://127.0.0.1:3000 | https://tomato-live-web.onrender.com |
| **API Base** | http://127.0.0.1:8000 | https://tomato-live-api-8za6.onrender.com |
| **Swagger / OpenAPI** | http://127.0.0.1:8000/docs | https://tomato-live-api-8za6.onrender.com/docs |
| **Health (readiness)** | http://127.0.0.1:8000/health/ready | https://tomato-live-api-8za6.onrender.com/health/ready |
| **Metrics (Prometheus)** | http://127.0.0.1:8000/metrics | https://tomato-live-api-8za6.onrender.com/metrics |

The live API is on a free plan and sleeps after 15 idle minutes, so the first request can take about a minute.

Deploy your own grading instance in one click using [`render.yaml`](render.yaml):  
`https://render.com/deploy?repo=https://github.com/RudraBhungaliya/Tomato-live`

> Local ports bind to `127.0.0.1` only so nobody on your network can reach the eval endpoints.

## Local Setup

```bash
# 1. Start Postgres, Redis, migrations, API, workers, and dashboard
docker compose up --build -d --wait

# 2. Run the full test suite against real Postgres and Redis
docker compose run --rm tests

# 3. Run the 200-order / 100-rider simulator (~3 minutes)
docker compose run --rm simulator

# 4. Run the HTTP evaluation contract checks (~45 seconds)
docker compose run --rm simulator python scripts/check_contract.py
```

Set `API_PORT` and `VITE_API_URL` if port `8000` is already in use. The compose file uses development-only secrets.

### Quick API Test

Checks health, creates test accounts and places an order. Needs `jq`.

```bash
API=http://127.0.0.1:8000
curl -fsS $API/health/ready | jq .

ACTORS=$(curl -fsS -X POST $API/api/eval/actors)
TOKEN=$(jq -r '.customers[0].token' <<<"$ACTORS")
BODY=$(jq '{restaurant_id: .restaurants[0].id, delivery_address: "12 MG Road",
            items: [{menu_item_id: .restaurants[0].menu[0].id, quantity: 2}]}' <<<"$ACTORS")

curl -fsS -X POST $API/api/orders -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d "$BODY" | jq '{id, status, payment_status, total}'
```

The order is `PLACED` with payment `PENDING`. `POST /api/eval/orders/:id/pay` plays the payment provider, after which the restaurant can accept it.

### Dashboard Development

`docker compose up` already serves the built dashboard. To work on `web/` with live reload, use Node 24 (as its image does) and free port 3000 first:

```bash
docker compose up -d --wait
docker compose stop web
cd web
npm ci
npm run dev
```

Open http://localhost:3000/#tower for the control tower. The dashboard calls `http://127.0.0.1:8000` unless you set `VITE_API_URL`. If Vite picks another port, add that origin to `CORS_ORIGINS`, since the API only allows port 3000 by default. `npm test` runs the unit tests and `npm run build` type-checks and builds.

### Checklist After Startup

```bash
docker compose ps
curl -fsS http://127.0.0.1:8000/health/ready
docker compose exec redis redis-cli ZCARD riders:geo
docker compose exec redis redis-cli XINFO GROUPS stream:dispatch
docker compose exec redis redis-cli XLEN stream:dispatch:dlq
docker compose exec postgres psql -U tomato -c "SELECT count(*) FROM dispatch_offers WHERE status = 'PENDING' AND expires_at < now() - interval '5 seconds'"
```

- [ ] **Services:** every container is healthy, and readiness reports `postgres` and `redis` as `ok`.
- [ ] **Redis GEO:** `riders:geo` grows once riders send locations. It is empty on a new stack.
- [ ] **Dispatch queue:** the `dispatchers` group has a `lag` and `pending` that return to 0, and the dead letter queue is empty.
- [ ] **Offer timeouts:** the last count is 0, because the reaper expires overdue offers every second.

`scripts/check_contract.py` tests all of this end to end, including a real 30 s timeout.

## Environment Configuration (`.env.example`)

Copy [`.env.example`](.env.example) to `.env` for local overrides. **Never commit `.env` or real secrets** — inject production secrets from a secret manager.

| Variable | Default / Example | Purpose |
|---|---|---|
| `APP_ENV` | `development` | `development`, `test`, `grading`, or `production`. Production refuses weak JWT/webhook secrets, `EVAL_ENABLED=true`, and wildcard CORS. |
| `EVAL_ENABLED` | `true` (dev/grading) | Mounts `/api/eval/*` bootstrap endpoints. **Refused when `APP_ENV=production`.** |
| `WEBHOOK_SECRET` | `whsec_aiopen_r2_test` | HMAC-SHA256 secret for `POST /api/payments/webhook`. Public test value is rejected in production. |
| `JWT_SECRET` | `dev-only-jwt-secret-change-me-0123456789` | HS256 signing key (≥ 32 chars required in `grading`/`production`). |
| `DATABASE_URL` | `postgresql+asyncpg://tomato:tomato@localhost:5432/tomato` | PostgreSQL 16 connection string (`postgres://` URLs are auto-normalized to `postgresql+asyncpg://`). |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis 7 URL (GEO, 60 s heartbeats, Streams, Pub/Sub, rate limits). |
| `CORS_ORIGINS` | *(empty)* | Extra comma-separated origins allowed by CORS (`*` rejected in production). Localhost origins are auto-allowed outside production. |
| `VITE_API_URL` | `http://127.0.0.1:8000` | API base URL baked into the `web/` dashboard at build time. |

Less common settings, with the defaults from [`app/config.py`](app/config.py):

| Variable | Default | Purpose |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Level of the JSON logs. |
| `DOCS_ENABLED` | `true` | Serves `/docs`. |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `20` / `10` | Postgres connections per process, and extra ones under load. |
| `REDIS_MAX_CONNECTIONS` | `200` | Redis connections per client; callers wait for a free one. |
| `LOCATION_TTL_SECONDS` | `60` | A rider without a ping for this long counts as offline. |
| `JWT_TTL_SECONDS` | `43200` | Token lifetime (12 hours). |
| `WEBHOOK_SIGNATURE_HEADER` | `X-Signature` | Header that carries the webhook signature. |
| `WEBHOOK_TOLERANCE_SECONDS` | `300` | Largest accepted age of a webhook timestamp. |
| `OFFER_TTL_SECONDS` | `30` | How long a rider has to accept an offer. |
| `DISPATCH_FANOUT` | `3` | Riders offered an order at once, per round. |

`docker-compose.yml` passes only the variables it lists, so add these under its `environment` to change them there.

Optional runtime flags documented in `.env.example`: `WORKERS_IN_API` (run workers inside a single API container), `DB_PGBOUNCER` (transaction pooling mode), `SUPPORT_LLM_ENABLED` / `SUPPORT_LLM_MODEL` / `ANTHROPIC_API_KEY` (optional LLM wording over deterministic facts), and `OTEL_EXPORTER_OTLP_ENDPOINT` (OpenTelemetry trace export).

## Test Logins & Actor Bootstrap

Fresh `customer`, `restaurant`, and `rider` accounts with ready-to-use JWTs are minted on every call to `POST /api/eval/actors` (no state carried over between runs).

```bash
curl -sS -X POST http://127.0.0.1:8000/api/eval/actors \
  -H "Content-Type: application/json" \
  -d '{"riders": 6, "restaurants": 2, "customers": 2, "rider_capacity": 2}' | jq .
```

Optional `near: {"lat": 23.02, "lng": 72.57}` places the spawned restaurants and riders around that coordinate; riders start online with a 60 s heartbeat. Without `near`, riders get no offers until they send a location.

> **Security note:** `EVAL_ENABLED=true` is enabled **only for local development and grading**. It hands out admin/actor tokens, so `app/config.py` refuses to boot with `EVAL_ENABLED=true` when `APP_ENV=production`. Delete any hosted grading deployment once judging concludes.

In the dashboard, pick your role at the top right (**Customer**, **Restaurant**, **Rider**, **Operations**):
- **Control tower:** `http://127.0.0.1:3000/#tower` — live map of riders (green free, amber busy, purple ring batched).
- **Dispatch lab:** `http://127.0.0.1:3000/#lab` — 20-rider race (1 × `200`, 19 × `409`) and late-accept simulator.
- **Live tracking:** `http://127.0.0.1:3000/#track` — SSE map with live `eta_seconds` and grounded support drawer.

![Ordering: the menu and the basket](docs/order.png)

![The dispatch lab: a late accept refused, and one winner out of twenty](docs/dispatch-lab.png)

## Required Endpoints & Tool Names

| Method & Path | Auth / Role | Contract Notes |
|---|---|---|
| `POST /api/orders` | `CUSTOMER` | Optional `Idempotency-Key` header (same body replays original order with `Idempotent-Replayed: true`; different body returns `422`). |
| `POST /api/orders/:id/status` | State-dependent | Transitions `PLACED → ACCEPTED → (PREPARING) → READY → PICKED_UP → DELIVERED` (`CANCELLED` before pickup). `ACCEPTED` requires `payment_status = PAID`; `PICKED_UP` requires `rider_id`. |
| `POST /api/riders/:id/location` | Matching `RIDER` | Hot path: Redis-only (`GEOADD` + 60 s `SETEX` heartbeat + Pub/Sub + `stream:locations`). Returns `204`. |
| `POST /api/riders/:id/offers/:offerId/accept` | Matching `RIDER` | Strict lock order `orders → riders → dispatch_offers`; returns `409 OFFER_EXPIRED` after 30 s or `409 ORDER_ALREADY_ASSIGNED` on loss. |
| `GET /api/orders/:id` | Participant / `ADMIN` | Returns order JSON including `id`, `status`, `total` (paise), `surge_multiplier`, `is_batched`, `rider_id`, `items`. |
| `GET /api/orders/:id/track` | Participant / `ADMIN` | SSE stream (`snapshot`, `status`, `location` with `eta_seconds`, `end`). Supports `Last-Event-ID` and `?access_token=` for `EventSource`. |
| `GET /api/riders/:id/offers` | Matching `RIDER` / `ADMIN` | Returns `{"offers": [{"offer_id", "order_id", "expires_at", "distance_m", "is_batched", ...}]}`. |
| `POST /api/payments/webhook` | HMAC `X-Signature` | `t=<unix>,v1=<hex HMAC-SHA256 of "<t>." + raw body>`. Forged/stale (±5 min) → `401`; replay → `200 {"result": "duplicate"}`. |
| `POST /api/support/ask` | Participant / `ADMIN` | Runs read-only tools **`get_order_snapshot`**, **`get_dispatch_history`**, **`classify_delay_reason`**; returns grounded `answer`, `delay_reason`, `tools_used`, `facts_snapshot`, `source`. |
| `POST /api/eval/actors` | `EVAL_ENABLED=true` only | Mints fresh `riders`, `restaurants`, `customers`, and `admin` actors with JWTs and requested `rider_capacity`. |
| `GET /docs` | Public | Interactive Swagger / OpenAPI UI. |

Additional endpoints: `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/restaurants`, `GET /api/orders/:id/timeline`, `POST /api/orders/:id/cancel`, `PATCH /api/riders/:id/availability`, `GET /api/riders/:id/offers/stream`, `POST /api/riders/:id/offers/:offerId/decline`, `GET /api/ops/overview`, `GET /api/ops/stream`, `GET /health/live`, `GET /health/ready`, `GET /metrics`.

All amounts (`total`, prices) are integers in **paise**. All errors share one envelope:

```json
{"error": {"code": "OFFER_EXPIRED", "message": "...", "details": {}, "request_id": "..."}}
```

## Feature Status Table

| ID | Requirement | Status | Verification / Notes |
|---|---|---|---|
| **M1** | Auth & roles (`CUSTOMER`, `RESTAURANT`, `RIDER`, `ADMIN` JWT), validation, consistent error envelope | PASS | `test_api.py`, `check_contract.py` |
| **M2** | Order state machine (`PLACED → ACCEPTED → READY → PICKED_UP → DELIVERED`), cancellation rules, idempotent creation | PASS | `test_state_machine.py`, `test_api.py` |
| **M3** | Rider locations (Redis `GEO`, 5 s pings, 60 s TTL auto-offline, batched Postgres breadcrumbs) | PASS | `app/services/locations.py`, `location_flusher` |
| **M4** | Async dispatch, nearest rider, 30 s timeout (`409 OFFER_EXPIRED`), zero double assignment, capacity enforced | PASS | `test_dispatch_races.py`, `test_outbox_recovery.py`, `check_contract.py` |
| **M5** | Live tracking via SSE (`GET /api/orders/:id/track`) with real-time `eta_seconds` and `Last-Event-ID` | PASS | `test_sse.py`, `check_contract.py` |
| **M6** | Signed payment webhook (HMAC-SHA256), forged/expired `401`, replay `200`, accept gated on payment | PASS | `test_payments.py`, `check_contract.py` |
| **M7** | Grounded AI support (`POST /api/support/ask`) via real DB tool calls and deterministic delay classification | PASS | `test_support.py`, `check_contract.py` |
| **G1** | Concurrency integration tests (20–25 concurrent riders racing one order: 1 wins, rest get `409`) | PASS | `test_dispatch_races.py`, `POST /api/eval/race?riders=20` |
| **G2** | Scale simulator: 200 orders, 100 moving riders | PASS | **200/200 delivered in 192 s**, **0** double assignments, **0** capacity violations |
| **Bonus 1** | 2-order route batching (≤ 2 km detour along active route) | PASS | `test_batching_and_surge.py` (127 batched second orders in simulator run) |
| **Bonus 2** | Surge-aware assignment (`1.0–2.0`, widens search radius without mutating `total`) | PASS | `test_batching_and_surge.py`, `app/services/surge.py` |
| **Bonus 3** | Sliding-window rate limiting (`429 RATE_LIMITED` + `Retry-After`) | PASS | `test_api.py`, `check_contract.py` |

### Verified Benchmark & Suite Numbers

- **Automated tests:** **187 passed** (`docker compose run --rm tests`, 22.18 s, real Postgres 16 + Redis 7)
- **HTTP contract checks:** **42/42 passed** (`python scripts/check_contract.py`, including real 31 s timeout wait)
- **Simulator (200 orders, 100 moving riders):** **200/200 delivered in 192 s**
- **Correctness:** **0** double assignments, **0** capacity violations
- **Latency (local Docker):**
  - `READY` → offer seen by rider: **p50 70 ms, p95 116 ms, p99 126 ms**
  - `READY` → assigned: **p50 95 ms, p95 141 ms, p99 161 ms**

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Port 8000 is already allocated | Move the API and rebuild the dashboard for it: `API_PORT=8001 VITE_API_URL=http://127.0.0.1:8001 docker compose up --build -d --wait` |
| Port 3000 is already allocated | Stop the other program, often a leftover `npm run dev`. The dashboard port is fixed in `docker-compose.yml`. |
| `/health/ready` is `503` with a failing `redis` check | See `docker compose ps redis` and `docker compose logs redis`. Services reconnect on their own, and orders wait in the outbox meanwhile. |
| Redis or Postgres connection refused when running Python outside Docker | Compose does not publish ports 6379 and 5432. Run it in a container, or point `REDIS_URL` and `DATABASE_URL` at your own servers. |
| Live tracking arrives in bursts or not at all | Something is buffering the stream. Use `curl -N`; behind a proxy, turn off response buffering (nginx: `proxy_buffering off`) and allow more than 15 s of silence. |
| An order stays `READY` without offers | No free rider nearby has sent a location in the last 60 s. Send one, or create actors with `near`. |
| The browser reports a CORS error | Add the dashboard's exact origin to `CORS_ORIGINS`. |

## Production Checklist

Set `APP_ENV=production`. Startup validation in `app/config.py` fails closed if any dev default, `EVAL_ENABLED=true`, or wildcard `CORS_ORIGINS` remains.

- **Image:** `docker build .` builds the minimal `runtime` target (no tests/dev tools).
- **Migrations:** Run `alembic upgrade head` before each deploy.
- **First admin:** `ADMIN_PASSWORD=... python -m app.cli create-admin you@example.com`
- **Redis:** Single primary with replicas and failover, AOF enabled, `maxmemory-policy noeviction`.
- **PgBouncer:** Set `DB_PGBOUNCER=true` for transaction pooling; configure `lock_timeout` and `statement_timeout` on the DB role.
- **Ingress:** Proxy idle timeout > 15 s for SSE; block `/metrics` from public traffic; set `FORWARDED_ALLOW_IPS`.
- **Observability:** Structured JSON logs with `request_id` propagated through outbox/stream/worker; Prometheus metrics on `/metrics` (API) and port `9100` (workers); optional OTLP tracing via `OTEL_EXPORTER_OTLP_ENDPOINT`. Key alerts: `outbox_oldest_due_seconds > 10`, growing `redis_stream_lag`, `dispatch_dlq_size > 0`, `dispatch_watchdog_total`, `double_assignments > 0`.

## AI Usage Log

| Tool | Where Used | Verification & Ownership |
|---|---|---|
| **Claude Code** | Initial FastAPI/worker/migration scaffolding, concurrency & outage test generation (`tests/`), React/Leaflet dashboard UI (`web/`), Render blueprint | Reviewed line-by-line; locking order, state machine invariants, webhook verification, and outbox semantics verified directly against real Postgres & Redis |
| **Antigravity** | Final pre-submission documentation polish (`README.md`, `ARCHITECTURE.md`, `.env.example`) and secret/hygiene audit | Verified against `app/config.py`, `migrations/`, `docker compose run --rm tests`, and `scripts/check_contract.py` |

All system architecture decisions, strict row-locking order (`orders → riders → dispatch_offers`), state machine transition rules, failure-recovery guarantees, and evaluation contracts were reviewed, tested, and verified directly by me.

## Known Limitations

- Refunds are flagged (`payment_status = REFUND_DUE`) but not issued to a live payment provider.
- JWTs last 12 hours without refresh tokens or revocation.
- All queries hit the primary Postgres node (no read-replica routing).
- Monthly partitions are created automatically; dropping old partitions is left to ops policy.
- Riders cannot unassign themselves after accepting; an admin must cancel the order.

## Contributors

- [Rudra Bhungaliya](https://github.com/RudraBhungaliya)
- [Claude](https://github.com/claude) (co-author, via [Claude Code](https://claude.com/claude-code))
