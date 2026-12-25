import anthropic
import httpx2
import pytest

from app.services import support
from tests.helpers import auth
from tests.sql import scalar


async def ask(world, order, question, actor=None):
    return await world.client.post(
        "/api/support/ask",
        json={"order_id": order["id"], "question": question},
        headers=auth(actor or world.customer),
    )


@pytest.fixture
def llm(settings, monkeypatch):
    """Replace the network under the real SDK client: llm(handler) -> captured requests."""
    settings(support_llm_enabled=True)

    def install(handler):
        requests = []

        def record(request):
            requests.append(request)
            return handler(request)

        client = anthropic.AsyncAnthropic(
            api_key="test",
            max_retries=0,
            http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(record)),
        )
        monkeypatch.setattr(support, "get_llm", lambda: client)
        return requests

    return install


def reply(text: str, stop_reason: str = "end_turn"):
    return httpx2.Response(
        200,
        json={
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-6",
            "content": [{"type": "text", "text": text}],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        },
    )


async def test_answer_is_grounded_in_the_audit_log(world):
    order = await world.place()
    before = (await ask(world, order, "Where is my order?")).json()
    assert "waiting for your payment" in before["answer"]
    await world.webhook(world.payment(order))
    await world.set_status(order, "ACCEPTED")
    after = (await ask(world, order, "Where is my order?")).json()
    assert "accepted by the restaurant" in after["answer"]
    assert after["source"] == "rules"
    assert len(after["grounded_on"]) == 3


async def test_refund_and_cancellation_questions_use_the_recorded_state(world):
    order = await world.place()
    await world.webhook(world.payment(order))
    assert "still cancel" in (await ask(world, order, "Can I cancel?")).json()["answer"]
    await world.client.post(
        f"/api/orders/{order['id']}/cancel",
        json={"reason": "Changed my mind"},
        headers=auth(world.customer),
    )
    assert "marked for a refund" in (await ask(world, order, "My refund?")).json()["answer"]
    assert "Changed my mind" in (await ask(world, order, "What happened?")).json()["answer"]


async def test_only_people_on_the_order_can_ask(world):
    order = await world.place()
    assert (await ask(world, order, "?", world.riders[0])).status_code == 403
    assert (await ask(world, order, "?", world.admin)).status_code == 200


@pytest.mark.parametrize("question", ["", "   ", "x" * 1001])
async def test_question_length_is_validated(world, question):
    assert (await ask(world, await world.place(), question)).status_code == 422


async def test_llm_gets_facts_without_personal_data_and_no_open_transaction(world, llm):
    in_transaction = []
    order = await world.place()

    requests = llm(lambda _: reply("It is waiting for payment."))
    body = (await ask(world, order, "Where is it?")).json()
    in_transaction.append(
        await scalar(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
            " AND state = 'idle in transaction'"
        )
    )
    assert (body["answer"], body["source"]) == ("It is waiting for payment.", "llm")
    assert in_transaction == [0]
    sent = requests[0].content.decode()
    assert "PAYMENT_PENDING" in sent
    assert "MG Road" not in sent
    assert "Eval Customer" not in sent


@pytest.mark.parametrize(
    "handler",
    [
        lambda _: httpx2.Response(529, json={"error": {"type": "overloaded_error"}}),
        lambda _: httpx2.Response(429, json={"error": {"type": "rate_limit_error"}}),
        lambda _: reply("I cannot", stop_reason="refusal"),
        lambda _: reply("Your order is", stop_reason="max_tokens"),
        lambda _: reply(""),
    ],
    ids=["overloaded", "rate-limited", "refusal", "truncated", "empty"],
)
async def test_llm_problems_fall_back_to_rules(world, llm, handler):
    order = await world.place()
    llm(handler)
    response = await ask(world, order, "Where is my order?")
    assert (response.status_code, response.json()["source"]) == (200, "rules")


async def test_llm_timeout_falls_back_to_rules(world, llm):
    def hang(request):
        raise httpx2.ReadTimeout("slow", request=request)

    order = await world.place()
    llm(hang)
    assert (await ask(world, order, "Where is my order?")).json()["source"] == "rules"
