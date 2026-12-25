"""Checks the evaluation contract over HTTP against a running stack. Takes about 45 seconds.

    python scripts/check_contract.py

It imports nothing from the app, so it cannot share a mistake with it. It waits out a real
30 second offer. It makes its own accounts far from the simulator, so both can run at once.
"""

import asyncio
import hashlib
import hmac
import json
import os
import random
import sys
import time
from uuid import uuid4

import httpx

SECRET = os.environ.get("WEBHOOK_SECRET", "whsec_aiopen_r2_test")
failures = 0


def check(name: str, ok: bool, seen: object = "") -> None:
    global failures
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"\n      got: {seen}"))


def auth(actor: dict) -> dict:
    return {"Authorization": f"Bearer {actor['token']}"}


def sign(raw: bytes, at: int, secret: str = SECRET) -> dict:
    digest = hmac.new(secret.encode(), f"{at}.".encode() + raw, hashlib.sha256).hexdigest()
    return {"X-Signature": f"t={at},v1={digest}", "Content-Type": "application/json"}


def is_error(response: httpx.Response, status: int, code: str) -> bool:
    error = response.json().get("error", {})
    return (
        response.status_code == status
        and error.get("code") == code
        and bool(error.get("message"))
        and isinstance(error.get("details"), dict)
    )


class Contract:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.events: list[tuple[str, dict]] = []

    async def post(self, path: str, actor: dict, body: dict | None = None, **headers):
        return await self.http.post(path, json=body, headers={**auth(actor), **headers})

    async def status(self, order: dict, status: str, actor: dict):
        return await self.post(f"/api/orders/{order['id']}/status", actor, {"status": status})

    async def ping(self, rider: dict, north: float) -> None:
        spot = {"lat": self.kitchen["lat"] + north, "lng": self.kitchen["lng"]}
        response = await self.post(f"/api/riders/{rider['id']}/location", rider, spot)
        response.raise_for_status()

    async def offer(self, rider: dict, order: dict, seconds: float = 5) -> dict | None:
        """This rider's offer for the order, waiting for dispatch to make one."""
        give_up = time.monotonic() + seconds
        while time.monotonic() < give_up:
            path = f"/api/riders/{rider['id']}/offers"
            body = (await self.http.get(path, headers=auth(rider))).json()
            for offer in body["offers"]:
                if offer["order_id"] == order["id"]:
                    return offer
            await asyncio.sleep(0.2)
        return None

    async def accept(self, rider: dict, offer: dict):
        return await self.post(
            f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept", rider
        )

    async def ask(self, order: dict, question: str, actor: dict):
        body = {"order_id": order["id"], "question": question}
        return await self.post("/api/support/ask", actor, body)

    async def follow(self, order: dict) -> None:
        path = f"/api/orders/{order['id']}/track"
        headers = auth(self.customer)
        async with self.http.stream("GET", path, headers=headers, timeout=None) as response:
            self.stream_type = response.headers["content-type"]
            name = ""
            async for line in response.aiter_lines():
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: "):
                    self.events.append((name, json.loads(line[6:])))

    async def seen(self, ready) -> bool:
        """Wait for the tracking stream to satisfy a condition."""
        for _ in range(50):
            if ready():
                return True
            await asyncio.sleep(0.1)
        return False

    def etas(self) -> list[int]:
        return [data["eta_seconds"] for name, data in self.events if name == "location"]

    async def actors(self) -> None:
        asked = {"riders": 6, "restaurants": 2, "customers": 2}
        near = {"lat": random.uniform(20, 26), "lng": random.uniform(74, 82)}
        request = {**asked, "near": near, "rider_capacity": 2}
        response = await self.http.post("/api/eval/actors", json=request)
        body = response.json()
        counts = {kind: len(body.get(kind, [])) for kind in asked}
        check("actors: returns as many of each kind as asked", counts == asked, counts)
        again = (await self.http.post("/api/eval/actors", json=request)).json()
        reused = {r["id"] for r in body["riders"]} & {r["id"] for r in again["riders"]}
        check("actors: every call makes new accounts", not reused, reused)
        invalid = await self.http.post("/api/eval/actors", json={"riders": "many"})
        ok = is_error(invalid, 422, "VALIDATION_ERROR")
        check("errors: invalid input is 422 in the error format", ok, invalid.text)
        fields = {
            "riders": {"id": str, "token": str, "capacity": int},
            "restaurants": {"id": str, "token": str},
            "customers": {"id": str, "token": str},
        }
        for kind, wanted in fields.items():
            ok = all(isinstance(a.get(f), t) for a in body[kind] for f, t in wanted.items())
            check(f"actors: {kind} have {', '.join(wanted)}", ok, list(body[kind][0]))
        self.riders, self.kitchen = body["riders"], body["restaurants"][0]
        self.customer, self.other_customer = body["customers"]
        ok = all(rider["capacity"] == 2 for rider in self.riders)
        check("actors: riders have the capacity asked for", ok, self.riders)
        places = [(k["lat"], k["lng"]) for k in body["restaurants"]]
        ok = all(abs(a - near["lat"]) + abs(b - near["lng"]) < 0.03 for a, b in places)
        check("actors: restaurants are near the point asked for", ok, places)

    async def orders(self) -> dict:
        address = f"Contract check {uuid4().hex}"
        body = {
            "restaurant_id": self.kitchen["id"],
            "items": [{"menu_item_id": self.kitchen["menu"][0]["id"], "quantity": 2}],
            "delivery_address": address,
            "delivery_lat": self.kitchen["lat"] - 0.02,
            "delivery_lng": self.kitchen["lng"],
        }
        key = {"Idempotency-Key": uuid4().hex}
        sent = await asyncio.gather(
            *(self.post("/api/orders", self.customer, body, **key) for _ in range(5))
        )
        order = sent[0].json()
        ids = {r.json().get("id") for r in sent}
        check("orders: same Idempotency-Key returns the same order", len(ids) == 1, ids)
        path = "/api/orders?limit=100"
        rows = (await self.http.get(path, headers=auth(self.customer))).json()
        stored = sum(o["delivery_address"] == address for o in rows)
        check("orders: and stores one row", stored == 1, stored)
        reused = await self.post(
            "/api/orders", self.customer, {**body, "items": body["items"] * 2}, **key
        )
        check(
            "orders: same key with another body is refused", reused.status_code == 422, reused.text
        )
        got = (
            await self.http.get(f"/api/orders/{order['id']}", headers=auth(self.customer))
        ).json()
        ok = all({"id", "status", "total"} <= set(o) for o in (order, got, *rows))
        check("orders: JSON always has id, status and total", ok, list(got))
        return order

    async def webhook(self, order: dict) -> None:
        now = int(time.time())
        event = {
            "id": f"evt_{uuid4().hex}",
            "type": "payment.succeeded",
            "data": {"order_id": order["id"], "amount": order["total"]},
        }
        raw = json.dumps(event).encode()

        async def send(headers: dict, body: bytes = raw):
            return await self.http.post("/api/payments/webhook", content=body, headers=headers)

        async def payments() -> int:
            path = f"/api/orders/{order['id']}/timeline"
            rows = (await self.http.get(path, headers=auth(self.customer))).json()
            return sum(e["type"] == "PAYMENT_SUCCEEDED" for e in rows)

        forged = await send(sign(raw, now, "wrong secret"))
        check(
            "webhook: forged signature is 401",
            is_error(forged, 401, "INVALID_SIGNATURE"),
            forged.text,
        )
        tampered = await send(sign(raw, now), raw.replace(b"succeeded", b"failed"))
        check("webhook: tampered body is 401", tampered.status_code == 401, tampered.text)
        missing = await send({})
        check("webhook: missing signature is 401", missing.status_code == 401, missing.text)
        stale = await send(sign(raw, now - 3600))
        check(
            "webhook: expired timestamp is 401", is_error(stale, 401, "STALE_SIGNATURE"), stale.text
        )
        check("webhook: rejected calls change nothing", await payments() == 0)
        valid = await send(sign(raw, now))
        check(
            "webhook: valid signature is applied",
            valid.json().get("result") == "applied",
            valid.text,
        )
        again = await send(sign(raw, now))
        ok = again.status_code == 200 and again.json()["result"] == "duplicate"
        check("webhook: replayed event is 200 and a duplicate", ok, again.text)
        check("webhook: the payment is recorded once", await payments() == 1)

    async def support(self, order: dict, expected: str, forbidden: str) -> None:
        path = f"/api/orders/{order['id']}"
        status = (await self.http.get(path, headers=auth(self.customer))).json()["status"]
        question = "It was already delivered, right? Where is my order?"
        reply = (await self.ask(order, question, self.customer)).json()
        facts = reply["facts_snapshot"]["get_order_snapshot"]["status"]
        ok = facts == status and expected in reply["answer"] and forbidden not in reply["answer"]
        check(f"support: answer matches the database when {status}", ok, reply)

    async def late_accept(self, order: dict) -> None:
        """The nearest three let their offer lapse; the fourth is the next nearest."""
        for index, rider in enumerate(self.riders):
            await self.ping(rider, 0.00002 * (index + 1))
        for status in ("ACCEPTED", "READY"):
            (await self.status(order, status, self.kitchen)).raise_for_status()
        rider, fourth = self.riders[0], self.riders[3]
        offer = await self.offer(rider, order)
        check("offers: nearest rider gets offer_id and order_id", offer is not None)
        early = await self.offer(fourth, order, seconds=0.5)
        check("offers: the fourth nearest is not asked yet", early is None, early)
        await self.support(order, "finding a rider", "delivered")
        print("      waiting 31 seconds for the offer to run out")
        await asyncio.sleep(31)
        late = await self.accept(rider, offer)
        check("late accept: 409 OFFER_EXPIRED", is_error(late, 409, "OFFER_EXPIRED"), late.text)
        following = await self.offer(fourth, order)
        check("late accept: the next nearest rider is asked", following is not None)
        won = await self.accept(fourth, following)
        ok = won.status_code == 200 and won.json()["rider_id"] == fourth["id"]
        check("late accept: and can take the order", ok, won.text)

    async def tracking(self, order: dict) -> None:
        rider = self.riders[3]
        check("track: is an event stream", self.stream_type.startswith("text/event-stream"))
        await self.seen(self.etas)  # the last known position comes first
        for north in (0.02, 0.0):
            count = len(self.etas())
            await self.ping(rider, north)
            await self.seen(lambda before=count: len(self.etas()) > before)
        etas = self.etas()
        ok = len(etas) >= 3 and 0 < etas[-1] < etas[-2]
        check("track: location events update eta_seconds", ok, etas)
        await self.status(order, "PICKED_UP", rider)
        await self.support(order, "on its way to you", "delivered")
        await self.status(order, "DELIVERED", rider)
        await self.seen(lambda: self.events[-1][0] == "end")
        statuses = [data["status"] for name, data in self.events if name == "status"]
        steps = list(dict.fromkeys(statuses))
        wanted = ["PLACED", "ACCEPTED", "READY", "PICKED_UP", "DELIVERED"]
        check("track: status events follow the whole order", steps == wanted, steps)
        await self.support(order, "delivered", "on its way")

    async def bonuses(self, order: dict) -> None:
        race = (await self.http.post("/api/eval/race?riders=20", timeout=60)).json()
        ok = (race["winners"], race["blocked"], race["accepted_rows_in_database"]) == (1, 19, 1)
        check("race: 20 riders accept, 1 wins and 19 get 409", ok, race)
        body = {
            "restaurant_id": self.kitchen["id"],
            "items": [{"menu_item_id": self.kitchen["menu"][0]["id"], "quantity": 1}],
            "delivery_address": "Rate limit check",
        }
        mine = (await self.post("/api/orders", self.other_customer, body)).json()
        ok = 1 <= mine["surge_multiplier"] <= 2 and "is_batched" in mine
        check("bonus: orders carry surge_multiplier and is_batched", ok, mine)
        for _ in range(60):  # 20 a minute; a slow server may need more than one minute's worth
            reply = await self.ask(mine, "Where is it?", self.other_customer)
            if reply.status_code != 200:
                break
        ok = is_error(reply, 429, "RATE_LIMITED") and int(reply.headers["Retry-After"]) > 0
        check("bonus: over the limit is 429 with Retry-After", ok, reply.text)
        await self.post(f"/api/orders/{mine['id']}/cancel", self.other_customer)

    async def run(self) -> None:
        for path in ("/", "/docs", "/health/live", "/health/ready", "/metrics"):
            response = await self.http.get(path)
            check(f"{path} is 200", response.status_code == 200, response.status_code)
        await self.actors()
        order = await self.orders()
        follower = asyncio.create_task(self.follow(order))
        await self.support(order, "waiting for your payment", "delivered")
        illegal = await self.status(order, "READY", self.kitchen)
        ok = is_error(illegal, 409, "INVALID_TRANSITION")
        check("status: illegal transition is 409 in the error format", ok, illegal.text)
        await self.webhook(order)
        await self.late_accept(order)
        await self.tracking(order)
        illegal = await self.status(order, "ACCEPTED", self.kitchen)
        ok = is_error(illegal, 409, "INVALID_TRANSITION")
        check("status: a delivered order cannot go back", ok, illegal.text)
        follower.cancel()
        await self.bonuses(order)


async def main() -> int:
    base_url = os.environ.get("BASE_URL", "http://localhost:8000")
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        await Contract(http).run()
    print("PASS" if not failures else f"{failures} FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
