"""ORM mapping. The schema itself (indexes, checks, partitions) lives in migrations/."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, DateTime, FetchedValue, ForeignKey, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
    }


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str]
    password_hash: Mapped[str]
    name: Mapped[str]
    role: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str]
    lat: Mapped[float]
    lng: Mapped[float]
    is_open: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    menu: Mapped[list["MenuItem"]] = relationship(lazy="raise", order_by="MenuItem.name")


class MenuItem(Base):
    __tablename__ = "menu_items"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    restaurant_id: Mapped[UUID] = mapped_column(ForeignKey("restaurants.id"))
    name: Mapped[str]
    price: Mapped[int]  # integer minor units (paise)
    available: Mapped[bool] = mapped_column(default=True)


class Rider(Base):
    __tablename__ = "riders"
    id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    name: Mapped[str]
    online: Mapped[bool] = mapped_column(default=True)
    active_orders: Mapped[int] = mapped_column(default=0)
    capacity: Mapped[int] = mapped_column(default=2)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    restaurant_id: Mapped[UUID] = mapped_column(ForeignKey("restaurants.id"))
    rider_id: Mapped[UUID | None] = mapped_column(ForeignKey("riders.id"))
    status: Mapped[str]
    payment_status: Mapped[str]
    total: Mapped[int]
    currency: Mapped[str]
    delivery_address: Mapped[str]
    delivery_lat: Mapped[float | None]
    delivery_lng: Mapped[float | None]
    surge_multiplier: Mapped[float] = mapped_column(default=1.0)
    batch_order_id: Mapped[UUID | None]  # the other order on the same trip
    idempotency_key: Mapped[str | None]
    request_hash: Mapped[str | None]
    dispatch_round: Mapped[int] = mapped_column(default=0)
    # A READY order still unassigned past this moment is re-dispatched by the reaper.
    dispatch_deadline_at: Mapped[datetime | None]
    ready_at: Mapped[datetime | None]
    assigned_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    items: Mapped[list["OrderItem"]] = relationship(lazy="raise", order_by="OrderItem.id")

    @property
    def is_batched(self) -> bool:
        return self.batch_order_id is not None

    @property
    def dropoff(self) -> tuple[float, float] | None:
        return None if self.delivery_lat is None else (self.delivery_lat, self.delivery_lng)


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"))
    menu_item_id: Mapped[UUID] = mapped_column(ForeignKey("menu_items.id"))
    name: Mapped[str]
    unit_price: Mapped[int]
    quantity: Mapped[int]


class DispatchOffer(Base):
    __tablename__ = "dispatch_offers"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"))
    rider_id: Mapped[UUID] = mapped_column(ForeignKey("riders.id"))
    round: Mapped[int]
    status: Mapped[str]
    distance_m: Mapped[int]
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    responded_at: Mapped[datetime | None]
    batch_order_id: Mapped[UUID | None]


class PaymentEvent(Base):
    __tablename__ = "payment_events"
    id: Mapped[str] = mapped_column(primary_key=True)
    type: Mapped[str]
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"))
    amount: Mapped[int]
    result: Mapped[str]
    payload: Mapped[dict[str, Any]]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())


class OrderEvent(Base):
    """Append-only audit log, partitioned by month on created_at."""

    __tablename__ = "order_events"
    id: Mapped[int] = mapped_column(BigInteger, FetchedValue(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), primary_key=True)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"))
    type: Mapped[str]
    status: Mapped[str]
    actor: Mapped[str]
    data: Mapped[dict[str, Any]]


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    stream: Mapped[str]
    type: Mapped[str]
    payload: Mapped[dict[str, Any]]
    headers: Mapped[dict[str, Any]]
    attempts: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    available_at: Mapped[datetime] = mapped_column(server_default=func.now())
    claimed_until: Mapped[datetime | None]
    published_at: Mapped[datetime | None]


class RiderLocation(Base):
    """Breadcrumb history, partitioned by month on created_at."""

    __tablename__ = "rider_location_history"
    stream_id: Mapped[str] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(primary_key=True)
    rider_id: Mapped[UUID]
    lat: Mapped[float]
    lng: Mapped[float]
