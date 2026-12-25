import json
import time
from uuid import UUID, uuid4

from httpx import AsyncClient, Response

from app.redis_client import get_redis
from app.security import sign_webhook
from app.services.dispatch import dispatch_order
from app.services.outbox import relay_batch


def auth(actor: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {actor['token']}"}


class World:
    """The seeded actors plus shortcuts through the public API."""

    def __init__(self, client: AsyncClient, actors: dict):
        self.client = client
        self.actors = actors
        self.customer = actors["customer"]
        self.restaurant = actors["restaurant"]
        self.admin = actors["admin"]
        self.riders = actors["riders"]
        self.detail = actors["restaurant_detail"]
        self.menu = self.detail["menu"]

    @classmethod
    async def create(cls, client: AsyncClient, riders: int = 3) -> "World":
        response = await client.get("/api/eval/actors", params={"riders": riders})
        assert response.status_code == 200, response.text
        return cls(client, response.json())

    def order_body(self, quantity: int = 1) -> dict:
        return {
            "restaurant_id": self.detail["id"],
            "items": [{"menu_item_id": self.menu[0]["id"], "quantity": quantity}],
            "delivery_address": "12 MG Road",
            "delivery_lat": 12.98,
            "delivery_lng": 77.60,
        }

    async def place(self, **body) -> dict:
        response = await self.client.post(
            "/api/orders", json={**self.order_body(), **body}, headers=auth(self.customer)
        )
        assert response.status_code == 201, response.text
        return response.json()

    async def webhook(self, payload: dict, *, timestamp=None, secret=None, body=None) -> Response:
        raw = json.dumps(payload).encode()
        header = sign_webhook(raw, timestamp or int(time.time()), secret)
        return await self.client.post(
            "/api/payments/webhook",
            content=body or raw,
            headers={"X-Signature": header, "Content-Type": "application/json"},
        )

    def payment(self, order: dict, **data) -> dict:
        return {
            "id": f"evt_{uuid4().hex}",
            "type": "payment.succeeded",
            "data": {"order_id": order["id"], "amount": order["total"], **data},
        }

    async def set_status(self, order: dict, status: str, actor: dict | None = None) -> Response:
        return await self.client.post(
            f"/api/orders/{order['id']}/status",
            json={"status": status},
            headers=auth(actor or self.restaurant),
        )

    async def ready_order(self) -> dict:
        order = await self.place()
        assert (await self.webhook(self.payment(order))).json()["result"] == "applied"
        for status in ("ACCEPTED", "READY"):
            response = await self.set_status(order, status)
            assert response.status_code == 200, response.text
        return response.json()

    async def locate(self, rider: dict, offset: float = 0.001) -> None:
        response = await self.client.post(
            f"/api/riders/{rider['id']}/location",
            json={"lat": self.detail["lat"] + offset, "lng": self.detail["lng"]},
            headers=auth(rider),
        )
        assert response.status_code == 204, response.text

    async def offers(self, rider: dict) -> list[dict]:
        response = await self.client.get(f"/api/riders/{rider['id']}/offers", headers=auth(rider))
        assert response.status_code == 200, response.text
        return response.json()["offers"]

    async def offered_order(self) -> dict:
        """A READY order offered to every located rider, up to the fanout."""
        for index, rider in enumerate(self.riders):
            await self.locate(rider, 0.001 * (index % 20 + 1))
        order = await self.ready_order()
        assert await dispatch_order(UUID(order["id"])) == "offered"
        await relay_batch(get_redis())
        return order

    async def accept(self, rider: dict, offer: dict) -> Response:
        return await self.client.post(
            f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept", headers=auth(rider)
        )

    async def get(self, order: dict) -> dict:
        response = await self.client.get(f"/api/orders/{order['id']}", headers=auth(self.customer))
        return response.json()
