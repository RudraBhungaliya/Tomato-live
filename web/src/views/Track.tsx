import { Bike, Check, ChevronRight, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { ApiError, api, message } from "../api";
import { CityMap, FitTo, PlaceMarker, type Point, RiderMarker, Route } from "../components/CityMap";
import { Support } from "../components/Support";
import { Badge, Empty, Notice, StreamPill, type Tone } from "../components/ui";
import { useNow, usePoll, useStream } from "../hooks";
import { STEPS, clock, duration, money, shortId, stepIndex } from "../lib";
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
const isOver = (status: OrderStatus) => status === "DELIVERED" || status === "CANCELLED";

function Stepper({ order, events }: { order: Order; events: OrderEvent[] }) {
  const current = stepIndex(order.status, events);
  const cancelled = order.status === "CANCELLED";
  return (
    <ol className="flex" aria-label="Order progress">
      {STEPS.map((step, i) => {
        const done = i < current || (i === current && order.status === "DELIVERED");
        const here = i === current && !done;
        const at = events.findLast((e) => e.type === step.event)?.created_at;
        const dot = cancelled && here
          ? "border-tomato bg-tomato text-black"
          : done
            ? "border-live bg-live text-black"
            : here
              ? "animate-beat border-busy bg-panel text-busy"
              : "border-white/15 bg-panel text-zinc-500";
        return (
          <li key={step.status} aria-current={here ? "step" : undefined} className="relative flex-1 text-center">
            {i > 0 && (
              <i className={`absolute top-3 right-1/2 h-0.5 w-full ${i <= current ? "bg-live" : "bg-white/10"}`} />
            )}
            <span className={`relative mx-auto grid size-6 place-items-center rounded-full border-2 ${dot}`}>
              {cancelled && here ? <X size={13} /> : done && <Check size={13} strokeWidth={3} />}
            </span>
            <p className={`mt-1.5 text-xs ${i <= current ? "text-zinc-100" : "text-zinc-500"}`}>{step.label}</p>
            <p className="num text-[11px] text-zinc-400">{i <= current && at ? clock(at) : " "}</p>
          </li>
        );
      })}
    </ol>
  );
}

function EtaCard({ order, ping }: { order: Order; ping: { at: number; data: Location } | null }) {
  const now = useNow(1000);
  let value = "–";
  let note = "Starts when a rider accepts the order";
  if (order.status === "DELIVERED") [value, note] = ["Done", "Delivered"];
  else if (order.status === "CANCELLED") note = "This order was cancelled";
  else if (order.rider_id && !ping) note = "Waiting for the rider's position";
  else if (order.rider_id && ping && ping.data.eta_seconds !== null) {
    value = duration(ping.data.eta_seconds - (now - ping.at) / 1000);
    note = order.status === "PICKED_UP" ? "To the customer" : "Via the restaurant to the customer";
  } else if (order.rider_id) note = "No drop-off coordinates on this order";
  const fact = "flex justify-between gap-6 text-zinc-400";
  return (
    <div className="card pointer-events-auto w-60 p-4">
      <p className="text-[11px] font-medium tracking-wide text-zinc-400">ETA</p>
      <p className="num text-4xl font-semibold text-white">{value}</p>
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

function Tracked(props: { orderId: string; token: string; restaurants: Restaurant[] }) {
  const { orderId, token } = props;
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
  useEffect(() => void refresh(), [refresh]);

  const state = useStream(`/api/orders/${orderId}/track`, token, {
    snapshot: (o: Order) => setOrder(o),
    order: () => void refresh(),
    location: (data: Location) => setPing({ at: Date.now(), data }),
    end: () => void refresh(),
  });

  if (error && !order) return <div className="p-4"><Notice tone="tomato">{error}</Notice></div>;
  if (!order) return <Empty title="Loading the order" />;

  const kitchen = props.restaurants.find((r) => r.id === order.restaurant_id);
  const from: Point | null = kitchen ? [kitchen.lat, kitchen.lng] : null;
  const home: Point | null = order.delivery_lat === null ? null : [order.delivery_lat, order.delivery_lng!];
  const rider: Point | null = ping && !isOver(order.status) ? [ping.data.lat, ping.data.lng] : null;
  const route = [rider, order.status === "PICKED_UP" ? null : from, home].filter((p): p is Point => p !== null);
  const frame = [from, home, rider].filter((p): p is Point => p !== null);

  return (
    <div className="flex h-full min-w-0 flex-col">
      <div className="space-y-4 border-b border-white/10 p-4">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <h2 className="text-base font-medium text-white">
            {kitchen?.name ?? "Order"} <span className="num text-zinc-400">{shortId(order.id)}</span>
          </h2>
          <Badge tone={TONE[order.status]}>{order.status}</Badge>
          {order.is_batched && <Badge tone="batch">Batched</Badge>}
          {order.payment_status !== "PAID" && <Badge>Payment {order.payment_status}</Badge>}
          <span className="num ml-auto text-zinc-300">{money(order.total)}</span>
          <StreamPill state={state} />
        </div>
        <Stepper order={order} events={events} />
      </div>
      <div className="relative min-h-72 flex-1">
        <CityMap zoom={14}>
          <FitTo points={frame} focus={`${order.id}${order.status}${rider !== null}`} />
          {rider && route.length > 1 && <Route points={route} color="#f59e0b" />}
          {from && <PlaceMarker at={from} kind="kitchen" label={kitchen!.name} />}
          {home && <PlaceMarker at={home} kind="home" label={order.delivery_address} />}
          {rider && <RiderMarker at={rider} status="ON_DELIVERY" batched={order.is_batched} large>Your rider</RiderMarker>}
        </CityMap>
        <div className="pointer-events-none absolute top-3 left-3 z-10"><EtaCard order={order} ping={ping} /></div>
      </div>
    </div>
  );
}

export function Track(props: {
  viewer: Actor;
  admin?: Actor;
  restaurants?: Restaurant[];
  orderId: string | null;
  onSelect: (id: string) => void;
}) {
  const { viewer, orderId, onSelect } = props;
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [places, setPlaces] = useState<Restaurant[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!props.restaurants) api<Restaurant[]>("/api/restaurants").then(setPlaces, () => {});
  }, [props.restaurants]);
  const restaurants = props.restaurants ?? places;

  usePoll(
    async () => {
      try {
        const list = await api<Order[]>("/api/orders?limit=60", { token: viewer.token });
        // Orders under way first; each group stays newest first.
        setOrders([...list.filter((o) => !isOver(o.status)), ...list.filter((o) => isOver(o.status))]);
        setError("");
      } catch (e) {
        setError(message(e));
      }
    },
    4000,
    viewer.token,
  );

  const first = orders?.find((o) => o.rider_id && !isOver(o.status)) ?? orders?.[0];
  useEffect(() => {
    if (!orderId && first) onSelect(first.id);
  }, [orderId, first, onSelect]);

  // An order opened from the control tower may belong to someone else.
  const own = !orderId || !orders || orders.some((o) => o.id === orderId);
  const token = own ? viewer.token : (props.admin ?? viewer).token;

  return (
    <div className="flex h-full flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
      <section aria-label="Orders" className="flex max-h-44 shrink-0 flex-col border-white/10 max-lg:border-b lg:max-h-none lg:w-60 lg:border-r">
        <h2 className="px-4 py-3 text-xs text-zinc-400">Orders of {viewer.name.replace(/^Eval /, "")}</h2>
        {error && <div className="px-3 pb-3"><Notice tone="tomato">{error}</Notice></div>}
        <ul className="flex-1 overflow-y-auto">
          {orders?.map((order) => (
            <li key={order.id}>
              <button
                type="button"
                aria-current={order.id === orderId}
                onClick={() => onSelect(order.id)}
                className={`flex w-full items-center gap-2 px-4 py-2.5 text-left transition-colors ${order.id === orderId ? "bg-white/10" : "hover:bg-white/5"}`}
              >
                <span className="min-w-0 flex-1">
                  <span className="num block text-zinc-100">{shortId(order.id)}</span>
                  <span className="block truncate text-xs text-zinc-400">
                    {restaurants.find((r) => r.id === order.restaurant_id)?.name}
                  </span>
                </span>
                {order.rider_id && !isOver(order.status) && <Bike size={14} className="text-busy" aria-label="Has a rider" />}
                <Badge tone={TONE[order.status]}>{order.status}</Badge>
              </button>
            </li>
          ))}
        </ul>
      </section>
      <section className="min-h-[36rem] min-w-0 flex-1 lg:min-h-0">
        {orderId ? (
          <Tracked key={orderId} orderId={orderId} token={token} restaurants={restaurants} />
        ) : orders ? (
          <Empty title="No orders yet">
            Run the simulator, or create an order in the{" "}
            <a href="#lab" className="inline-flex items-center text-zinc-100 underline">
              dispatch lab <ChevronRight size={14} aria-hidden />
            </a>
          </Empty>
        ) : (
          !error && <Empty title="Loading orders" />
        )}
      </section>
      {orderId && <Support key={`s${orderId}`} orderId={orderId} token={token} />}
    </div>
  );
}
