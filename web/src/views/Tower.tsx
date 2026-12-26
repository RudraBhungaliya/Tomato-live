import { ShieldCheck } from "lucide-react";
import type { ReactNode } from "react";
import { CityMap, PlaceMarker, type Point, RiderMarker, Route } from "../components/CityMap";
import { Badge, DOTS, OrderId, Skeleton } from "../components/ui";
import { clock, describeEvent, riderName, shortId } from "../lib";
import type { Overview } from "../types";

function Kpi({ label, value, children }: { label: string; value: ReactNode; children?: ReactNode }) {
  return (
    <div className="card min-w-36 flex-1 px-4 py-3 backdrop-blur-md">
      <p className="text-[11px] font-medium tracking-wide text-zinc-300">{label}</p>
      <div className="num mt-0.5 text-3xl font-semibold text-white">{value}</div>
      <div className="mt-0.5 h-4 truncate text-xs text-zinc-400">{children}</div>
    </div>
  );
}

function Legend() {
  const row = "flex items-center gap-2";
  const dot = "size-2.5 rounded-full";
  return (
    <div className="card pointer-events-auto hidden space-y-1 px-3 py-2 backdrop-blur-md text-xs text-zinc-300 lg:block">
      <p className={row}><i className={`${dot} bg-live`} /> Free</p>
      <p className={row}><i className={`${dot} bg-busy`} /> On delivery</p>
      <p className={row}><i className={`${dot} bg-busy outline-2 outline-batch`} /> Two orders, one trip</p>
      <p className={row}><i className={`${dot} bg-zinc-500`} /> Offline or silent for 60 s</p>
    </div>
  );
}

function LiveMap({ overview }: { overview: Overview }) {
  const riders = new Map(overview.riders.map((r) => [r.id, r]));
  const kitchens = new Map(overview.restaurants.map((r) => [r.id, r]));
  const at = (p?: { lat: number | null; lng: number | null }): Point | null =>
    p && p.lat !== null && p.lng !== null ? [p.lat, p.lng] : null;
  const present = (points: (Point | null)[]) => points.filter((p): p is Point => p !== null);

  return (
    <CityMap>
      {overview.offers.map((offer) => {
        const order = overview.orders.find((o) => o.id === offer.order_id);
        const points = present([at(order && kitchens.get(order.restaurant_id)), at(riders.get(offer.rider_id))]);
        return points.length === 2 && <Route key={offer.id} points={points} color="#2fd191" faint />;
      })}
      {overview.orders.map((order) => {
        const home = at({ lat: order.delivery_lat, lng: order.delivery_lng });
        const rider = order.rider_id ? at(riders.get(order.rider_id)) : null;
        const stops = order.status === "PICKED_UP" ? [rider, home] : [rider, at(kitchens.get(order.restaurant_id)), home];
        return (
          <div key={order.id}>
            {rider && <Route points={present(stops)} color={order.is_batched ? "#a99bff" : "#ffb347"} />}
            {home && <PlaceMarker at={home} kind="home" label={`Order ${shortId(order.id)}, ${order.status}`} />}
          </div>
        );
      })}
      {overview.restaurants.map((r) => (
        <PlaceMarker key={r.id} at={[r.lat, r.lng]} kind="kitchen" label={r.name} />
      ))}
      {overview.riders.map((rider) => {
        const point = at(rider);
        return (
          point && (
            <RiderMarker key={rider.id} at={point} status={rider.status} batched={rider.is_batched}>
              {riderName(rider.name)}: {rider.active_orders} of {rider.capacity} orders
            </RiderMarker>
          )
        );
      })}
    </CityMap>
  );
}

export function Tower(props: { overview: Overview | null; onOpenOrder: (id: string) => void }) {
  const { overview } = props;
  if (!overview)
    return <Skeleton label="Waiting for the first update" blocks={5} className="grid gap-2 sm:grid-cols-5" />;
  const { stats, orders_by_status: by } = overview;
  const doubles = stats.double_assignments_24h;

  return (
    <div className="relative flex h-full flex-col overflow-y-auto lg:block lg:overflow-hidden">
      <div className="relative z-0 h-[55vh] shrink-0 lg:absolute lg:inset-0 lg:h-auto">
        <LiveMap overview={overview} />
      </div>

      <div className="order-first flex flex-wrap gap-2 p-3 lg:absolute lg:inset-x-0 lg:top-0 lg:right-80 lg:z-10">
        <Kpi
          label="ONLINE RIDERS"
          value={
            <span className="flex items-center gap-2">
              {overview.online_riders}
              {overview.online_riders > 0 && <i className="size-2 animate-beat rounded-full bg-live text-live" />}
            </span>
          }
        >
          {overview.riders.filter((r) => r.status === "FREE").length} free
        </Kpi>
        <Kpi label="ACTIVE ORDERS" value={overview.active_orders}>
          {by.READY ?? 0} ready, {by.PICKED_UP ?? 0} picked up
        </Kpi>
        <Kpi
          label="DISPATCH P95"
          value={
            stats.dispatch_p95_ms === null ? "–" : (
              <>
                {stats.dispatch_p95_ms}
                <span className="ml-1 text-sm font-normal text-zinc-400">ms</span>
              </>
            )
          }
        >
          To first offer, 1 h
        </Kpi>
        <Kpi
          label="SURGE"
          value={
            <span className={overview.surge_multiplier > 1 ? "text-busy" : ""}>
              {overview.surge_multiplier.toFixed(1)}x
            </span>
          }
        >
          {overview.surge_multiplier > 1 ? "Searching wider" : "Supply covers demand"}
        </Kpi>
        <Kpi
          label="DOUBLE ASSIGNMENTS"
          value={
            <span className={`flex items-center gap-2 ${doubles ? "text-tomato" : "text-live"}`}>
              {doubles}
              {!doubles && <ShieldCheck size={18} aria-hidden />}
            </span>
          }
        >
          {stats.losing_offers_24h} losing offers
        </Kpi>
      </div>

      <div className="pointer-events-none absolute bottom-3 left-3 z-10 hidden lg:block">
        <Legend />
      </div>

      <aside
        aria-label="Live events"
        className="card m-3 flex min-h-64 backdrop-blur-md flex-col lg:absolute lg:inset-y-0 lg:right-0 lg:z-10 lg:w-[19rem]"
      >
        <div className="flex items-center justify-between border-b border-white/10 px-4 py-3">
          <h2 className="font-display text-sm font-medium text-white">Live events</h2>
          <Badge>{stats.delivered_24h} delivered, 24 h</Badge>
        </div>
        <ol className="flex-1 overflow-y-auto">
          {overview.events.length === 0 && (
            <li className="p-4 text-zinc-400">
              Nothing yet. Order some food, or run the simulator.
            </li>
          )}
          {overview.events.map((event) => {
            const { label, tone, detail } = describeEvent(event);
            return (
              <li
                key={event.id}
                className="flex animate-enter gap-3 border-b border-white/5 px-4 py-2.5"
              >
                <i className={`mt-1.5 size-2 shrink-0 rounded-full shadow-[0_0_8px_currentColor] ${DOTS[tone]}`} />
                <div className="min-w-0 flex-1">
                  <p className="text-zinc-100">{label}</p>
                  {detail && <p className="truncate text-xs text-zinc-400">{detail}</p>}
                </div>
                <div className="num text-right text-xs text-zinc-400">
                  <OrderId id={event.order_id} />
                  <p>
                    <button
                      type="button"
                      onClick={() => props.onOpenOrder(event.order_id)}
                      className="mr-2 text-zinc-200 underline decoration-white/20 underline-offset-2 hover:decoration-white"
                    >
                      Track
                    </button>
                    {clock(event.created_at)}
                  </p>
                </div>
              </li>
            );
          })}
        </ol>
      </aside>
    </div>
  );
}
