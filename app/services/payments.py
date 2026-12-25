"""Applies verified payment provider events exactly once."""

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import transaction
from app.models import Order, PaymentEvent
from app.schemas import PaymentWebhook
from app.services.events import record_event
from app.services.orders import apply_transition, lock_order
from app.state_machine import OrderStatus, Role


async def process_payment(event: PaymentWebhook, payload: dict) -> str:
    async with transaction() as session:
        # An unknown order raises 404 and records nothing, so the provider's retry can work.
        order = await lock_order(session, event.data.order_id)
        result = _decide(order, event)
        inserted = await session.scalar(
            pg_insert(PaymentEvent)
            .values(
                id=event.id,
                type=event.type,
                order_id=order.id,
                amount=event.data.amount,
                result=result,
                payload=payload,
            )
            .on_conflict_do_nothing(index_elements=["id"])
            .returning(PaymentEvent.id)
        )
        if inserted is None:
            return "duplicate"

        details = {"payment_event_id": event.id, "amount": event.data.amount}
        if result == "applied":
            order.payment_status = "PAID"
            await apply_transition(session, order, OrderStatus.CONFIRMED, Role.SYSTEM, details)
        elif result == "refund_due":
            order.payment_status = "REFUND_DUE"
            await record_event(session, order, "PAYMENT_AFTER_CANCEL", Role.SYSTEM, details)
        elif result == "failed":
            order.payment_status = "FAILED"
            await record_event(session, order, "PAYMENT_FAILED", Role.SYSTEM, details)
        elif result == "amount_mismatch":
            await record_event(
                session,
                order,
                "PAYMENT_AMOUNT_MISMATCH",
                Role.SYSTEM,
                {**details, "expected": order.total},
            )
        return result


def _decide(order: Order, event: PaymentWebhook) -> str:
    if event.type == "payment.failed":
        # A late failure must not undo a payment that already went through.
        return "failed" if order.status == OrderStatus.PENDING_PAYMENT else "ignored"
    if event.data.amount != order.total or event.data.currency not in (None, order.currency):
        return "amount_mismatch"
    if order.status == OrderStatus.PENDING_PAYMENT:
        return "applied"
    if order.status == OrderStatus.CANCELLED and order.payment_status != "REFUND_DUE":
        return "refund_due"
    return "ignored"
