from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.config import get_settings
from app.ratelimit import limit
from app.schemas import PaymentWebhook, WebhookResult
from app.security import verify_webhook
from app.services.payments import process_payment

router = APIRouter(prefix="/api/payments", tags=["payments"])


@router.post(
    "/webhook",
    dependencies=[Depends(limit("webhook", "rate_limit_webhook_per_minute"))],
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": PaymentWebhook.model_json_schema()}},
        }
    },
)
async def webhook(request: Request) -> WebhookResult:
    """Signature header: `t=<unix>,v1=<hex HMAC-SHA256 of "<t>." + raw body>`.

    `result` is `applied`, `failed`, `duplicate`, `ignored`, `refund_due` or `amount_mismatch`.
    """
    raw = await request.body()
    verify_webhook(raw, request.headers.get(get_settings().webhook_signature_header))
    try:
        event = PaymentWebhook.model_validate_json(raw)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors(include_url=False)) from None
    return WebhookResult(result=await process_payment(event, event.model_dump(mode="json")))
