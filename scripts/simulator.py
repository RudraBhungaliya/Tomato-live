"""Drives a running stack through its public API and proves no order is assigned twice.

    python scripts/simulator.py --orders 200 --riders 100

Riders travel to the restaurant and then to the customer, listen on their offer stream, and
race to accept. `--pace demo` spreads the orders out so there is something to watch on the
dashboard; `--pace fast` measures throughput. Latency is measured here, on
one clock: from sending READY until the first rider sees the offer, and until assignment.
Needs EVAL_ENABLED=true. Set DATABASE_URL to also check the result in Postgres.
"""

import argparse
import asyncio
import json
import os
import random
import sys
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx

from app.security import sign_webhook

LEFTOVER_AGE = timedelta(minutes=10)
PACES = {
    # orders per second, seconds between pings, seconds for a full trip
    "fast": (10, 2, 1),
    "demo": (1.5, 2, 30),
}


class Simulation:
    def __init__(self, client: httpx.AsyncClient, actors: dict, orders: int, pace: str):
        self.client = client
        self.actors = actors
        self.count = orders
        self.rate, self.ping_every, self.trip_seconds = PACES[pace]
        self.kitchens = {k["id"]: k for k in actors["restaurants"]}
        self.positions: dict[str, tuple[float, float]] = {}
        self.routes: dict[str, list[tuple[tuple[float, float], float]]] = {}
        self.ready_at: dict[str, float] = {}
        self.first_offer: dict[str, float] = {}
        self.assigned: dict[str, float] = {}
        self.winners: dict[str, list[str]] = {}
        self.delivered: set[str] = set()
        self.responses: Counter = Counter()
        self.batched = 0
        self.done = asyncio.Event()
        self.background: set[asyncio.Task] = set()

    async def call(self, method: str, path: str, actor: dict | None = None, **kwargs):
        headers = kwargs.pop("headers", {})
        if actor:
            headers["Authorization"] = f"Bearer {actor['token']}"
        for attempt in range(5):
            try:
                response = await self.client.request(method, path, headers=headers, **kwargs)
            except httpx.TransportError:  # every call here is safe to repeat
                if attempt == 4:
                    raise
                await asyncio.sleep(0.2)
                continue
            if response.status_code not in (429, 503):
                break
            await asyncio.sleep(float(response.headers.get("Retry-After", 1)) + attempt)
        if response.status_code >= 400 and response.status_code != 409:
            raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
        return response

    async def move(self, rider: dict) -> None:
        """Ping forever: towards the next stop of the route, or cruising around."""
        me = rider["id"]
        near = random.choice(list(self.kitchens.values()))
        self.positions[me] = (
            near["lat"] + random.uniform(-0.02, 0.02),
            near["lng"] + random.uniform(-0.02, 0.02),
        )
        self.routes[me] = []
        heading = (0.0, 0.0)
        while not self.done.is_set():
            lat, lng = self.positions[me]
            if self.routes[me]:
                (to_lat, to_lng), arrive_at = self.routes[me][0]
                left = max(arrive_at - time.perf_counter(), 0.01)
                share = min(self.ping_every / left, 1)
                lat, lng = lat + (to_lat - lat) * share, lng + (to_lng - lng) * share
            else:
                if random.random() < 0.2 or heading == (0.0, 0.0):
                    heading = (random.uniform(-3e-4, 3e-4), random.uniform(-3e-4, 3e-4))
                lat, lng = lat + heading[0], lng + heading[1]
            self.positions[me] = (lat, lng)
            await self.call(
                "POST", f"/api/riders/{me}/location", rider, json={"lat": lat, "lng": lng}
            )
            await asyncio.sleep(self.ping_every * random.uniform(0.8, 1.2))

    async def travel(self, rider_id: str, stop: tuple[float, float]) -> None:
        """Queue a stop and wait until the rider gets there."""
        route = self.routes[rider_id]
        begins = max([time.perf_counter(), *(at for _, at in route)])
        leg = (stop, begins + self.trip_seconds / 2 * random.uniform(0.7, 1.3))
        route.append(leg)
        await asyncio.sleep(leg[1] - time.perf_counter())
        self.positions[rider_id] = stop
        route.remove(leg)

    async def listen(self, rider: dict) -> None:
        path = f"/api/riders/{rider['id']}/offers/stream"
        headers = {"Authorization": f"Bearer {rider['token']}"}
        seen: set[str] = set()
        while not self.done.is_set():
            try:
                async with self.client.stream(
                    "GET", path, headers=headers, timeout=None
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if line.startswith("data: ["):
                            self.consider(rider, json.loads(line[6:]), seen)
            except httpx.TransportError:
                await asyncio.sleep(0.5)  # then reconnect, as a rider's app would

    def consider(self, rider: dict, offers: list[dict], seen: set[str]) -> None:
        for offer in offers:
            # Leave orders created elsewhere, such as in the dispatch lab, alone.
            if offer["offer_id"] in seen or offer["order_id"] not in self.ready_at:
                continue
            seen.add(offer["offer_id"])
            self.first_offer.setdefault(offer["order_id"], time.perf_counter())
            self.background.add(asyncio.create_task(self.serve(rider, offer)))

    async def serve(self, rider: dict, offer: dict) -> None:
        await asyncio.sleep(random.uniform(0, 0.05))  # close enough together to race
        path = f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept"
        response = await self.call("POST", path, rider)
        order_id = offer["order_id"]
        if response.status_code == 409:
            self.responses[response.json()["error"]["code"]] += 1
            return
        self.responses["ACCEPTED"] += 1
        self.assigned.setdefault(order_id, time.perf_counter())
        self.winners.setdefault(order_id, []).append(rider["id"])
        self.batched += response.json()["is_batched"]
        kitchen, order = offer["restaurant"], response.json()
        stops = {
            "PICKED_UP": (kitchen["lat"], kitchen["lng"]),
            "DELIVERED": (order["delivery_lat"], order["delivery_lng"]),
        }
        for status, stop in stops.items():
            await self.travel(rider["id"], stop)
            await self.call(
                "POST", f"/api/orders/{order_id}/status", rider, json={"status": status}
            )
        self.delivered.add(order_id)
        if len(self.delivered) == self.count:
            self.done.set()

    async def place(self, number: int) -> None:
        await asyncio.sleep(number / self.rate)
        customer, restaurant = self.actors["customer"], self.actors["restaurant"]
        detail = random.choice(list(self.kitchens.values()))
        body = {
            "restaurant_id": detail["id"],
            "items": [{"menu_item_id": random.choice(detail["menu"])["id"], "quantity": 1}],
            "delivery_address": f"House {number}",
            "delivery_lat": detail["lat"] + random.uniform(-0.02, 0.02),
            "delivery_lng": detail["lng"] + random.uniform(-0.02, 0.02),
        }
        key = {"Idempotency-Key": str(uuid4())}
        order = (await self.call("POST", "/api/orders", customer, json=body, headers=key)).json()
        event = {
            "id": f"evt_sim_{order['id']}",
            "type": "payment.succeeded",
            "data": {"order_id": order["id"], "amount": order["total"]},
        }
        raw = json.dumps(event).encode()
        signature = {"X-Signature": sign_webhook(raw, int(time.time()))}
        await self.call("POST", "/api/payments/webhook", content=raw, headers=signature)
        path = f"/api/orders/{order['id']}/status"
        await self.call("POST", path, restaurant, json={"status": "ACCEPTED"})
        self.ready_at[order["id"]] = time.perf_counter()
        await self.call("POST", path, restaurant, json={"status": "READY"})

    async def finish_leftovers(self) -> None:
        """An interrupted run leaves riders full and orders unassigned; clear both first."""

        async def orders(actor: dict, status: str) -> list[dict]:
            path = f"/api/orders?limit=100&status={status}"
            return (await self.call("GET", path, actor)).json()

        async def deliver(rider: dict) -> int:
            waiting = await orders(rider, "READY")
            carried = await orders(rider, "PICKED_UP")
            for order in waiting:
                path = f"/api/orders/{order['id']}/status"
                await self.call("POST", path, rider, json={"status": "PICKED_UP"})
            for order in waiting + carried:
                path = f"/api/orders/{order['id']}/status"
                await self.call("POST", path, rider, json={"status": "DELIVERED"})
            return len(waiting + carried)

        delivered = sum(await asyncio.gather(*(deliver(r) for r in self.actors["riders"])))
        old = datetime.now(UTC) - LEFTOVER_AGE  # newer ones may belong to someone at the dashboard
        abandoned = [
            order
            for order in await orders(self.actors["admin"], "READY")
            if order["rider_id"] is None and datetime.fromisoformat(order["ready_at"]) < old
        ]
        for order in abandoned:
            body = {"reason": "Left over from an earlier run"}
            await self.call(
                "POST", f"/api/orders/{order['id']}/cancel", self.actors["admin"], json=body
            )
        if delivered or abandoned:
            print(f"Earlier runs: finished {delivered} deliveries, cancelled {len(abandoned)}")

    async def run(self, seconds: float) -> None:
        riders = self.actors["riders"]
        await self.finish_leftovers()
        forever = [asyncio.create_task(self.move(r)) for r in riders]
        forever += [asyncio.create_task(self.listen(r)) for r in riders]
        await asyncio.sleep(2)  # everyone has a position and a stream
        try:
            async with asyncio.timeout(seconds):
                await asyncio.gather(*(self.place(n) for n in range(self.count)))
                await self.done.wait()
        except TimeoutError:
            print(f"Timed out after {seconds:.0f}s")
        failures = [t for t in (*forever, *self.background) if t.done() and t.exception()]
        for task in forever:
            task.cancel()
        await asyncio.gather(*forever, *self.background, return_exceptions=True)
        for task in failures[:5]:
            print(f"Task failed: {task.exception()!r}")


def percentiles(name: str, samples: list[float]) -> None:
    ordered = sorted(samples)
    if not ordered:
        print(f"{name:<24} no samples")
        return
    p50, p95, p99 = (
        ordered[min(len(ordered) - 1, int(len(ordered) * q))] * 1000 for q in (0.50, 0.95, 0.99)
    )
    print(f"{name:<24} p50 {p50:7.0f} ms   p95 {p95:7.0f} ms   p99 {p99:7.0f} ms")


async def check_database(url: str, order_ids: list[str]) -> bool:
    import asyncpg

    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        doubles = await conn.fetchval(
            "SELECT count(*) FROM (SELECT order_id FROM dispatch_offers WHERE status = 'ACCEPTED'"
            " AND order_id = ANY($1::uuid[]) GROUP BY 1 HAVING count(*) > 1) t",
            order_ids,
        )
        repeated = await conn.fetchval(
            "SELECT count(*) FROM (SELECT order_id FROM order_events WHERE type = 'OFFER_ACCEPTED'"
            " AND order_id = ANY($1::uuid[]) GROUP BY 1 HAVING count(*) > 1) t",
            order_ids,
        )
        drift = await conn.fetchval(
            "SELECT count(*) FROM riders r WHERE active_orders <> (SELECT count(*) FROM orders o"
            " WHERE o.rider_id = r.id AND o.status IN ('READY', 'PICKED_UP'))"
        )
        # Replay each rider's load. Events are written under the rider's lock, so ids are in order.
        overloaded = await conn.fetchval(
            "SELECT count(DISTINCT load.rider_id) FROM ("
            "  SELECT o.rider_id, sum(CASE e.type WHEN 'OFFER_ACCEPTED' THEN 1 ELSE -1 END)"
            "    OVER (PARTITION BY o.rider_id ORDER BY e.id) AS carried"
            "  FROM order_events e JOIN orders o ON o.id = e.order_id"
            "  WHERE o.rider_id IS NOT NULL"
            "    AND e.type IN ('OFFER_ACCEPTED', 'ORDER_DELIVERED', 'ORDER_CANCELLED')"
            ") load JOIN riders r ON r.id = load.rider_id WHERE load.carried > r.capacity"
        )
    finally:
        await conn.close()
    print(f"Postgres: orders with two accepted offers {doubles}, assigned twice {repeated}")
    print(f"Postgres: riders whose load counter disagrees with their orders {drift}")
    print(f"Postgres: riders ever above their capacity {overloaded}")
    return doubles == repeated == drift == overloaded == 0


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default=os.environ.get("BASE_URL", "http://localhost:8000"))
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--pace", choices=PACES, default="fast")
    parser.add_argument("--timeout", type=float, default=300)
    args = parser.parse_args()

    limits = httpx.Limits(max_connections=args.riders + 200)
    async with httpx.AsyncClient(base_url=args.base_url, limits=limits, timeout=30) as client:
        response = await client.get("/api/eval/actors", params={"riders": args.riders})
        if response.status_code == 404:
            print("The simulator needs EVAL_ENABLED=true on the API")
            return 2
        response.raise_for_status()
        simulation = Simulation(client, response.json(), args.orders, args.pace)
        started = time.perf_counter()
        await simulation.run(args.timeout)
        elapsed = time.perf_counter() - started

    s = simulation
    print(f"\n{args.orders} orders, {args.riders} moving riders, {elapsed:.1f}s")
    print(f"Delivered {len(s.delivered)}/{args.orders}; accept responses: {dict(s.responses)}")
    print(f"Second orders batched onto a trip {s.batched}")
    percentiles(
        "READY to offer seen",
        [t - s.ready_at[o] for o, t in s.first_offer.items() if o in s.ready_at],
    )
    percentiles(
        "READY to assigned", [t - s.ready_at[o] for o, t in s.assigned.items() if o in s.ready_at]
    )
    doubles = sum(len(w) > 1 for w in s.winners.values())
    print(f"API: orders won by more than one rider {doubles}")
    ok = doubles == 0 and len(s.delivered) == args.orders
    if url := os.environ.get("DATABASE_URL"):
        ok = await check_database(url, list(s.ready_at)) and ok
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
