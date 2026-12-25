"""Request and response bodies. Requests reject unknown fields."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.state_machine import OrderStatus

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]
# Redis GEO only accepts latitudes inside the Web Mercator range.
Lat = Annotated[float, Field(ge=-85.05, le=85.05)]
Lng = Annotated[float, Field(ge=-180, le=180)]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RegisterIn(In):
    email: Email
    password: str = Field(min_length=8, max_length=128)
    name: Text
    role: Literal["CUSTOMER", "RIDER"] = "CUSTOMER"


class LoginIn(In):
    email: Email
    password: str = Field(max_length=128)


class UserOut(Out):
    id: UUID
    email: str
    name: str
    role: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class MenuItemIn(In):
    name: Text
    price: int = Field(gt=0, le=10_000_000, description="Minor units (paise)")


class RestaurantIn(In):
    name: Text
    lat: Lat
    lng: Lng
    owner_email: Email
    owner_password: str = Field(min_length=8, max_length=128)
    menu: list[MenuItemIn] = Field(min_length=1, max_length=200)


class MenuItemOut(Out):
    id: UUID
    name: str
    price: int
    available: bool


class RestaurantOut(Out):
    id: UUID
    name: str
    lat: float
    lng: float
    is_open: bool


class RestaurantDetail(RestaurantOut):
    menu: list[MenuItemOut]


class OrderItemIn(In):
    menu_item_id: UUID
    quantity: int = Field(ge=1, le=50)


class OrderCreate(In):
    restaurant_id: UUID
    items: list[OrderItemIn] = Field(min_length=1, max_length=50)
    delivery_address: Text
    delivery_lat: Lat | None = None
    delivery_lng: Lng | None = None

    @model_validator(mode="after")
    def _coordinates_together(self):
        if (self.delivery_lat is None) != (self.delivery_lng is None):
            raise ValueError("delivery_lat and delivery_lng must be sent together")
        return self


class StatusChange(In):
    status: OrderStatus
    reason: Text | None = None


class CancelIn(In):
    reason: Text | None = None


class OrderItemOut(Out):
    menu_item_id: UUID
    name: str
    unit_price: int
    quantity: int


class OrderOut(Out):
    id: UUID
    status: OrderStatus
    total: int = Field(description="Minor units (paise), same unit as menu prices")
    currency: str
    payment_status: str
    customer_id: UUID
    restaurant_id: UUID
    rider_id: UUID | None
    items: list[OrderItemOut]
    delivery_address: str
    delivery_lat: float | None
    delivery_lng: float | None
    surge_multiplier: float = Field(description="Demand when ordered; total is unaffected")
    is_batched: bool
    batch_order_id: UUID | None
    ready_at: datetime | None
    assigned_at: datetime | None
    created_at: datetime
    updated_at: datetime


class OrderEventOut(Out):
    id: int
    type: str
    status: str
    actor: str
    data: dict[str, Any]
    created_at: datetime


class LocationIn(In):
    lat: Lat
    lng: Lng


class AvailabilityIn(In):
    online: bool


class RiderOut(Out):
    id: UUID
    name: str
    online: bool
    active_orders: int
    capacity: int


class OfferOut(BaseModel):
    offer_id: UUID
    order_id: UUID
    rider_id: UUID
    status: str
    distance_m: int
    created_at: datetime
    expires_at: datetime
    order_total: int
    restaurant: RestaurantOut
    delivery_address: str
    is_batched: bool
    batch_order_id: UUID | None


class OfferList(BaseModel):
    offers: list[OfferOut]


class Spot(BaseModel):
    lat: Lat
    lng: Lng


class EvalActorsIn(In):
    """With `near` or `rider_capacity`, new accounts are made; otherwise the shared demo ones."""

    riders: int = Field(5, ge=1, le=500)
    restaurants: int = Field(5, ge=1, le=100)
    customers: int = Field(2, ge=1, le=500)
    near: Spot | None = None
    rider_capacity: int | None = Field(None, ge=1, le=10)


class PaymentData(BaseModel):
    order_id: UUID
    amount: int = Field(gt=0)
    currency: str | None = None


class PaymentWebhook(BaseModel):
    """Unknown fields are allowed: providers add them without notice."""

    id: str = Field(min_length=1, max_length=200)
    type: Literal["payment.succeeded", "payment.failed"]
    data: PaymentData


class WebhookResult(BaseModel):
    received: bool = True
    result: str


class SupportAsk(In):
    order_id: UUID
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


DelayReason = Literal[
    "ON_TIME",
    "PAYMENT_PENDING",
    "PREP_TIME_EXCEEDED",
    "NO_RIDER_AVAILABLE",
    "WAITING_FOR_ACCEPTANCE",
    "IN_TRANSIT_DELAY",
]


class SupportAnswer(BaseModel):
    order_id: UUID
    answer: str
    source: Literal["llm", "rules"]
    delay_reason: DelayReason
    tools_used: list[str]
    facts_snapshot: dict[str, Any] = Field(description="Each tool's output, as used")
    grounded_on: list[int] = Field(description="order_events ids the answer was based on")


class RiderPin(BaseModel):
    id: UUID
    name: str
    status: Literal["FREE", "ON_DELIVERY", "OFFLINE"]
    is_batched: bool = Field(description="Carrying two orders as one trip")
    active_orders: int
    capacity: int
    lat: float | None
    lng: float | None
    last_seen: datetime | None


class OrderPin(Out):
    id: UUID
    status: str
    total: int
    restaurant_id: UUID
    rider_id: UUID | None
    payment_status: str
    is_batched: bool
    batch_order_id: UUID | None
    delivery_address: str
    delivery_lat: float | None
    delivery_lng: float | None
    created_at: datetime


class OpenOffer(Out):
    id: UUID
    order_id: UUID
    rider_id: UUID
    round: int
    expires_at: datetime


class OpsEvent(OrderEventOut):
    order_id: UUID


class Stats(BaseModel):
    delivered_24h: int
    losing_offers_24h: int
    double_assignments_24h: int
    dispatch_p95_ms: int | None


class SystemState(BaseModel):
    dlq_depth: int
    stream_backlog: int
    outbox_backlog: int
    rate_limiter: Literal["ok", "failing open"]


class Overview(Out):
    generated_at: datetime
    surge_multiplier: float
    online_riders: int
    active_orders: int
    orders_by_status: dict[str, int]
    stats: Stats
    system: SystemState
    riders: list[RiderPin]
    orders: list[OrderPin]
    restaurants: list[RestaurantOut]
    offers: list[OpenOffer]
    events: list[OpsEvent]
