import { Bike, Check, ChefHat, type LucideIcon, PackageCheck, PartyPopper, Receipt, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, message, post } from "../api";
import { CityMap, FitTo, PlaceMarker, type Point, RiderMarker, Route } from "../components/CityMap";
import { Supernova } from "../components/Cosmos";
import { Support } from "../components/Support";
import { Badge, Button, Empty, Notice, OrderId, Skeleton, StreamPill, type Tone } from "../components/ui";
import { useNow, usePoll, useStream } from "../hooks";
import {
  STEPS,
  clock,
  duration,
  headline,
  isOver,
  money,
  shortId,
  statusLabel,
  stepIndex,
} from "../lib";
import type { Actor, Location, Order, OrderEvent, OrderStatus, Restaurant } from "../types";

const TONE: Record<OrderStatus, Tone> = {
  PLACED: "quiet",
  ACCEPTED: "quiet",
  PREPARING: "quiet",
  READY: "busy",
  PICKED_UP: "busy",
  DELIVERED: "live",
  CANCELLED: "tomato",
};

const STEP_ICONS: LucideIcon[] = [Receipt, ChefHat, PackageCheck, Bike, PartyPopper];

function Stepper({ order, events }: { order: Order; events: OrderEvent[] }) {
  const current = stepIndex(order.status, events);
  const cancelled = order.status === "CANCELLED";
  return (
    <ol className="flex" aria-label="Order progress">
      {STEPS.map((step, i) => {
        const done = i < current || (i === current && order.status === "DELIVERED");
        const here = i === current && !done;
        const at = events.findLast((e) => e.type === step.event)?.created_at;
        const Icon = STEP_ICONS[i]!;
        const dot = cancelled && here
          ? "border-tomato bg-tomato text-black"
          : done
            ? "border-live bg-live text-black"
            : here
              ? "animate-beat border-busy bg-panel text-busy scale-110"
              : "border-white/15 bg-panel text-zinc-500";
        return (
          <li key={step.status} aria-current={here ? "step" : undefined} className="relative flex-1 text-center">
            {i > 0 && (
              <i className={`absolute top-[17px] right-1/2 h-0.5 w-full transition-colors duration-700 ${i <= current ? "bg-live shadow-[0_0_10px_var(--color-live)]" : "bg-white/10"}`} />
            )}
            <span className={`relative mx-auto grid size-9 place-items-center rounded-full border-2 transition-all duration-500 ${dot}`}>
              {cancelled && here ? <X size={16} aria-hidden /> : done ? <Check size={16} strokeWidth={3} aria-hidden /> : <Icon size={16} aria-hidden />}
            </span>
            <p className={`mt-1.5 text-xs ${i <= current ? "text-zinc-100" : "text-zinc-500"}`}>{step.label}</p>
            <p className="num text-[11px] text-zinc-400">{i <= current && at ? clock(at) : " "}</p>
          </li>
        );
      })}
    </ol>
  );
}

function Cancel({ order, token, onDone }: { order: Order; token: string; onDone: () => void }) {
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState("");
  if (order.status !== "PLACED" && order.status !== "ACCEPTED") return null;
  const cancel = async () => {
    try {
      await post(`/api/orders/${order.id}/cancel`, token, { reason: "Cancelled by the customer" });
      onDone();
    } catch (e) {
      setError(message(e)); // the kitchen may have moved on in the meantime
    }
    setAsking(false);
  };
  return (
    <div className="flex flex-wrap items-center gap-2">
      {asking ? (
        <>
          <span>Cancel this order?</span>
          <Button className="py-1.5 text-xs" onClick={cancel}>
            Yes, cancel it
          </Button>
          <Button className="py-1.5 text-xs" onClick={() => setAsking(false)}>
            Keep it
          </Button>
        </>
      ) : (
        <Button className="py-1.5 text-xs" onClick={() => setAsking(true)}>
          Cancel order
        </Button>
      )}
      {error && <span className="text-tomato">{error}</span>}
    </div>
  );
}

function EtaCard({ order, ping }: { order: Order; ping: { at: number; data: Location } | null }) {
  const now = useNow(1000);
  let value = "–";
  let note = "Shown once a rider has your order";
  if (order.status === "DELIVERED") [value, note] = ["Done", "Delivered"];
  else if (order.status === "CANCELLED") note = "This order was cancelled";
  else if (order.rider_id && !ping) note = "Waiting for the rider's position";
  else if (order.rider_id && ping && ping.data.eta_seconds !== null) {
    value = duration(ping.data.eta_seconds - (now - ping.at) / 1000);
    note = order.status === "PICKED_UP" ? "Coming straight to you" : "Includes the stop at the restaurant";
  } else if (order.rider_id) note = "No drop-off coordinates on this order";
  const fact = "flex justify-between gap-6 text-zinc-400";
  return (
    <div className="card pointer-events-auto w-60 p-4 backdrop-blur-md">
      <p className="text-[11px] font-medium tracking-wide text-zinc-400">ARRIVING IN</p>
      <p className="num sunrise-text text-5xl font-semibold">{value}</p>
      <p className="text-xs text-zinc-400">{note}</p>
      {ping && !isOver(order.status) && ping.data.distance_km !== null && (
        <dl className="num mt-3 space-y-1 border-t border-white/10 pt-3 text-xs">
          <div className={fact}><dt>Distance</dt><dd className="text-zinc-100">{ping.data.distance_km.toFixed(2)} km</dd></div>
          <div className={fact}><dt>Speed</dt><dd className="text-zinc-100">{ping.data.speed_kmh?.toFixed(0)} km/h</dd></div>
        </dl>
      )}
    </div>
  );
}

function Tracked(props: { orderId: string; token: string; restaurants: Restaurant[]; refreshes: number }) {
  const { orderId, token, refreshes } = props;
  const [order, setOrder] = useState<Order | null>(null);
  const [events, setEvents] = useState<OrderEvent[]>([]);
  const [ping, setPing] = useState<{ at: number; data: Location } | null>(null);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    try {
      const [o, e] = await Promise.all([
        api<Order>(`/api/orders/${orderId}`, { token }),
        api<OrderEvent[]>(`/api/orders/${orderId}/timeline`, { token }),
      ]);
      setOrder(o);
      setEvents(e);
      setError("");
    } catch (e) {
      setError(e instanceof ApiError && e.status === 403 ? "This account cannot see that order" : message(e));
    }
  }, [orderId, token]);
  useEffect(() => void refresh(), [refresh, refreshes]);

  const state = useStream(`/api/orders/${orderId}/track`, token, {
    snapshot: (o: Order) => setOrder(o),
    status: () => void refresh(),
    location: (data: Location) => setPing({ at: Date.now(), data }),
    end: () => void refresh(),
  });

  // Celebrate an arrival you watched, not one that was already over when you opened it.
  const before = useRef<OrderStatus | null>(null);
  const [arrived, setArrived] = useState(false);
  const status = order?.status;
  useEffect(() => {
    if (!status) return;
    if (status === "DELIVERED" && before.current && before.current !== status) setArrived(true);
    before.current = status;
  }, [status]);

  if (error && !order) return <div className="p-4"><Notice tone="tomato">{error}</Notice></div>;
  if (!order) return <Skeleton label="Loading the order" className="space-y-4" block="h-32" />;

  const kitchen = props.restaurants.find((r) => r.id === order.restaurant_id);
  const from: Point | null = kitchen ? [kitchen.lat, kitchen.lng] : null;
  const home: Point | null = order.delivery_lat === null ? null : [order.delivery_lat, order.delivery_lng!];
  const rider: Point | null = ping && !isOver(order.status) ? [ping.data.lat, ping.data.lng] : null;
  const route = [rider, order.status === "PICKED_UP" ? null : from, home].filter((p): p is Point => p !== null);
  const frame = [from, home, rider].filter((p): p is Point => p !== null);

  return (
    <div className="relative flex h-full min-w-0 flex-col">
      {arrived && <Supernova />}
      <div className="space-y-4 border-b border-white/10 bg-base/40 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-display text-lg font-medium text-white md:text-xl" aria-live="polite">
              {headline(order)}
            </h2>
            <p className="mt-1 text-zinc-400">
              {kitchen?.name ?? "Order"}, <OrderId id={order.id} />,{" "}
              {order.items.map((i) => `${i.quantity} x ${i.name}`).join(", ")},{" "}
              <span className="num">{money(order.total)}</span>
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {order.is_batched && <Badge tone="batch">Shared trip</Badge>}
            <StreamPill state={state} />
          </div>
        </div>
        {error && <Notice tone="tomato">{error}. This may be out of date.</Notice>}
        <Stepper order={order} events={events} />
        <Cancel order={order} token={token} onDone={refresh} />
      </div>
      <div className="relative min-h-72 flex-1">
        <CityMap zoom={14}>
          <FitTo points={frame} focus={`${order.id}${order.status}${rider !== null}`} />
          {rider && route.length > 1 && <Route points={route} color="#ffb347" />}
          {from && <PlaceMarker at={from} kind="kitchen" label={kitchen!.name} />}
          {home && <PlaceMarker at={home} kind="home" label={order.delivery_address} />}
          {rider && <RiderMarker at={rider} status="ON_DELIVERY" batched={order.is_batched} large>Your rider</RiderMarker>}
        </CityMap>
        <div className="pointer-events-none absolute top-3 left-3 z-10"><EtaCard order={order} ping={ping} /></div>
      </div>
    </div>
  );
}

function OrderList(props: {
  title: string;
  orders: Order[];
  restaurants: Restaurant[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  if (props.orders.length === 0) return null;
  return (
    <>
      <h2 className="px-4 pt-4 pb-2 text-xs text-zinc-400">{props.title}</h2>
      <ul>
        {props.orders.map((order) => (
          <li key={order.id}>
            <button
              type="button"
              aria-current={order.id === props.selected}
              onClick={() => props.onSelect(order.id)}
              className={`flex w-full items-center gap-2 px-4 py-2.5 text-left transition-colors ${order.id === props.selected ? "bg-white/10" : "hover:bg-white/5"}`}
            >
              <span className="min-w-0 flex-1">
                <span className="block truncate text-zinc-100">
                  {props.restaurants.find((r) => r.id === order.restaurant_id)?.name ?? "Order"}
                </span>
                <span className="num block text-xs text-zinc-400">
                  #{shortId(order.id)} {money(order.total)}
                </span>
              </span>
              {order.rider_id && !isOver(order.status) && (
                <Bike size={14} className="text-busy" aria-label="Has a rider" />
              )}
              <Badge tone={TONE[order.status]}>{statusLabel(order.status)}</Badge>
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}

export function Track(props: {
  viewer: Actor;
  admin?: Actor;
  /** In the demo everyone shares one customer account; these ids were ordered in this browser. */
  mine: string[] | null;
  refreshes: number;
  restaurants: Restaurant[];
  orderId: string | null;
  onSelect: (id: string) => void;
}) {
  const { viewer, orderId, onSelect, restaurants, mine } = props;
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [error, setError] = useState("");

  usePoll(
    async () => {
      try {
        const list = await api<Order[]>("/api/orders?limit=60", { token: viewer.token });
        // Orders under way first; each group stays newest first.
        setOrders([
          ...list.filter((o) => !isOver(o.status)),
          ...list.filter((o) => isOver(o.status)),
        ]);
        setError("");
      } catch (e) {
        setError(message(e));
      }
    },
    3000,
    `${viewer.token}${props.refreshes}`,
  );

  const yours = orders?.filter((o) => !mine || mine.includes(o.id)) ?? [];
  const others = orders?.filter((o) => mine && !mine.includes(o.id)) ?? [];
  const first = yours[0] ?? others.find((o) => o.rider_id && !isOver(o.status)) ?? others[0];
  useEffect(() => {
    if (!orderId && first) onSelect(first.id);
  }, [orderId, first, onSelect]);

  // An order opened from the control tower may belong to someone else.
  const own = !orderId || !orders || mine?.includes(orderId) || orders.some((o) => o.id === orderId);
  const token = own ? viewer.token : (props.admin ?? viewer).token;
  const list = { restaurants, selected: orderId, onSelect };

  return (
    <div className="flex h-full flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
      <section
        aria-label="Orders"
        className="max-h-44 shrink-0 overflow-y-auto border-white/10 max-lg:border-b lg:max-h-none lg:w-64 lg:border-r"
      >
        {error && (
          <div className="p-3">
            <Notice tone="tomato">{error}</Notice>
          </div>
        )}
        {!orders && !error && (
          <Skeleton label="Loading your orders" className="space-y-2" block="h-10" />
        )}
        <OrderList title="Your orders" orders={yours} {...list} />
        <OrderList title="Other live orders in this demo" orders={others} {...list} />
      </section>
      <section className="min-h-[36rem] min-w-0 flex-1 lg:min-h-0">
        {orderId ? (
          <Tracked key={orderId} orderId={orderId} token={token} restaurants={restaurants} refreshes={props.refreshes} />
        ) : orders ? (
          <Empty title="No orders yet">
            <a
              href="#order"
              className="sunrise mt-3 inline-block rounded-xl px-4 py-2.5 font-medium text-black"
            >
              Order food
            </a>
          </Empty>
        ) : (
          !error && <Skeleton label="Loading your orders" className="space-y-4" block="h-32" />
        )}
      </section>
      {orderId && <Support key={`s${orderId}`} orderId={orderId} token={token} />}
    </div>
  );
}
