"""Auth, error format, limits, health and metrics."""

from uuid import UUID

import pytest
from redis.asyncio import Redis

from app import ratelimit
from app.main import app, create_app
from app.services.dispatch import dispatch_order
from tests.helpers import World, auth


async def test_register_login_and_me(client):
    account = {"email": "Asha@Example.com", "password": "correct horse", "name": "Asha"}
    created = await client.post("/api/auth/register", json=account)
    assert created.status_code == 201
    assert (await client.post("/api/auth/register", json=account)).status_code == 409
    login = await client.post(
        "/api/auth/login", json={"email": "asha@example.com", "password": "correct horse"}
    )
    token = {"token": login.json()["access_token"]}
    assert (await client.get("/api/auth/me", headers=auth(token))).json()["name"] == "Asha"
    for email, password in (("asha@example.com", "wrong"), ("nobody@example.com", "wrong")):
        response = await client.post("/api/auth/login", json={"email": email, "password": password})
        assert response.status_code == 401


async def test_privileged_roles_cannot_self_register(client):
    for role in ("ADMIN", "RESTAURANT"):
        body = {"email": "x@y.zz", "password": "password1", "name": "X", "role": role}
        assert (await client.post("/api/auth/register", json=body)).status_code == 422


async def test_seeded_accounts_have_no_password_login(world):
    body = {"email": "eval-admin@eval.tomato.invalid", "password": "!"}
    assert (await world.client.post("/api/auth/login", json=body)).status_code == 401


async def test_admin_creates_a_restaurant(world):
    body = {
        "name": "Dosa Corner",
        "lat": 12.9,
        "lng": 77.6,
        "owner_email": "owner@example.com",
        "owner_password": "password1",
        "menu": [{"name": "Dosa", "price": 9000}],
    }
    url = "/api/restaurants"
    assert (await world.client.post(url, json=body)).status_code == 401
    denied = await world.client.post(url, json=body, headers=auth(world.customer))
    assert denied.status_code == 403
    created = await world.client.post(url, json=body, headers=auth(world.admin))
    assert created.json()["menu"][0]["price"] == 9000
    assert (await world.client.get(f"{url}/{created.json()['id']}")).json() == created.json()


@pytest.mark.parametrize(
    "method,path,status,code",
    [
        ("GET", "/api/nope", 404, "NOT_FOUND"),
        ("DELETE", "/api/orders", 405, "METHOD_NOT_ALLOWED"),
        ("GET", "/api/orders", 401, "UNAUTHORIZED"),
        ("GET", "/api/restaurants/not-a-uuid", 422, "VALIDATION_ERROR"),
    ],
)
async def test_every_error_has_the_same_shape(client, method, path, status, code):
    response = await client.request(method, path)
    assert response.status_code == status
    error = response.json()["error"]
    assert error["code"] == code
    assert set(error) == {"code", "message", "details", "request_id"}
    assert isinstance(error["details"], dict)


async def test_unknown_fields_are_rejected(world):
    response = await world.client.post(
        "/api/orders", json={**world.order_body(), "total": 1}, headers=auth(world.customer)
    )
    assert response.status_code == 422


async def test_body_limit_covers_chunked_uploads(client):
    async def chunks():
        for _ in range(70):
            yield b"x" * 1024

    for content in (b"x" * 70_000, chunks()):
        response = await client.post("/api/auth/login", content=content)
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


async def test_request_id_is_echoed_only_when_safe(client):
    async def sent_back(value):
        response = await client.get("/health/live", headers={"X-Request-ID": value})
        return response.headers["x-request-id"]

    assert await sent_back("abc-123") == "abc-123"
    assert await sent_back("bad id\twith spaces") != "bad id\twith spaces"


async def test_rate_limit_is_per_user(world, settings):
    settings(rate_limit_per_minute=3)
    codes = [
        (await world.client.get("/api/orders", headers=auth(world.customer))).status_code
        for _ in range(5)
    ]
    assert codes == [200, 200, 200, 429, 429]
    blocked = await world.client.get("/api/orders", headers=auth(world.customer))
    assert 0 < int(blocked.headers["retry-after"]) <= 60
    assert blocked.headers["x-ratelimit-remaining"] == "0"
    other = await world.client.get("/api/orders", headers=auth(world.admin))
    assert other.headers["x-ratelimit-remaining"] == "2"
    assert other.status_code == 200


async def test_redis_outage_fails_open_for_limits_and_closed_for_readiness(world, monkeypatch):
    async with Redis.from_url("redis://127.0.0.1:1/0") as dead:
        for module in ("app.ratelimit", "app.services.locations", "app.routes.ops"):
            monkeypatch.setattr(f"{module}.get_redis", lambda: dead)
        monkeypatch.setattr(ratelimit, "_skip_until", 0.0)
        headers = auth(world.riders[0])
        assert (await world.client.get("/api/restaurants")).status_code == 200
        location = await world.client.post(
            f"/api/riders/{world.riders[0]['id']}/location",
            json={"lat": 1, "lng": 1},
            headers=headers,
        )
        assert location.status_code == 503
        assert location.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        ready = await world.client.get("/health/ready")
        assert ready.status_code == 503
        assert ready.json()["checks"]["postgres"] == "ok"
        assert (await world.client.get("/health/live")).status_code == 200


async def test_ready_docs_and_metrics(world):
    assert (await world.client.get("/health/ready")).json()["status"] == "ok"
    assert (await world.client.get("/docs")).status_code == 200
    order = await world.place()
    metrics = (await world.client.get("/metrics")).text
    assert 'route="/api/orders"' in metrics
    await world.get(order)
    metrics = (await world.client.get("/metrics")).text
    assert 'route="/api/orders/{order_id}"' in metrics
    assert order["id"] not in metrics
    for name in ("sse_active_connections", "dispatch_latency_seconds", "redis_stream_lag"):
        assert name in metrics


async def test_eval_routes_do_not_exist_when_disabled(settings):
    assert "/api/eval/actors" in app.openapi()["paths"]
    settings(eval_enabled=False)
    assert "/api/eval/actors" not in create_app().openapi()["paths"]


async def test_eval_actors_honours_the_requested_counts(client):
    asked = {"riders": 7, "restaurants": 6, "customers": 3}
    body = (await client.post("/api/eval/actors", json=asked)).json()
    assert {kind: len(body[kind]) for kind in asked} == asked
    for kind in asked:
        assert len({actor["id"] for actor in body[kind]}) == asked[kind]
    assert all(rider["capacity"] == 2 for rider in body["riders"])
    assert (await client.post("/api/eval/actors", json={"riders": 0})).status_code == 422

    # Every id and token works: any customer can order from any kitchen, whose owner sees it.
    kitchen, customer = body["restaurants"][5], body["customers"][2]
    order = await client.post(
        "/api/orders",
        json={
            "restaurant_id": kitchen["id"],
            "items": [{"menu_item_id": kitchen["menu"][0]["id"], "quantity": 1}],
            "delivery_address": "12 MG Road",
        },
        headers=auth(customer),
    )
    assert order.status_code == 201
    seen = await client.get(f"/api/orders/{order.json()['id']}", headers=auth(kitchen))
    assert seen.status_code == 200


async def test_eval_actors_defaults(client):
    body = (await client.post("/api/eval/actors")).json()
    assert [len(body[k]) for k in ("riders", "restaurants", "customers")] == [5, 5, 2]
    assert len((await client.post("/api/eval/actors?riders=9")).json()["riders"]) == 9


async def test_eval_actors_near_a_point_are_new_and_ready_for_dispatch(client):
    near = {"lat": 19.076, "lng": 72.8777}
    asked = {"riders": 4, "restaurants": 2, "customers": 1, "near": near, "rider_capacity": 1}
    first, second = [(await client.post("/api/eval/actors", json=asked)).json() for _ in range(2)]
    for kind in ("riders", "restaurants", "customers"):
        assert not {a["id"] for a in first[kind]} & {a["id"] for a in second[kind]}
    assert [r["capacity"] for r in second["riders"]] == [1] * 4
    kitchen, other = second["restaurants"]
    assert (kitchen["lat"], kitchen["lng"]) == (near["lat"], near["lng"])
    assert abs(other["lat"] - near["lat"]) + abs(other["lng"] - near["lng"]) < 0.02

    # The riders get offers without a ping of their own, and capacity 1 means one order.
    world = World(client, second)
    busy = second["riders"][0]
    for taken in (True, False):
        order = await world.ready_order()
        assert (await world.set_status(order, "CANCELLED", other)).status_code == 403
        assert await dispatch_order(UUID(order["id"])) == "offered"
        mine = [o for o in await world.offers(busy) if o["order_id"] == order["id"]]
        assert bool(mine) == taken
        if taken:
            assert (await world.accept(busy, mine[0])).status_code == 200


async def test_eval_actors_rejects_what_it_does_not_understand(client):
    for bad in ({"rider": 5}, {"near": {"lat": 1}}, {"rider_capacity": 0}):
        assert (await client.post("/api/eval/actors", json=bad)).status_code == 422
