import { Bike, ChefHat, Clock } from "lucide-react";
import { useState } from "react";
import { api, message, post } from "../api";
import { Badge, Button, Notice, OrderId, Skeleton } from "../components/ui";
import { useNow, usePoll } from "../hooks";
import { money } from "../lib";
import type { Actor, Order, OrderStatus, Restaurant } from "../types";

const SHOWN = 20;
const COLUMNS: { title: string; hint: string; statuses: OrderStatus[] }[] = [
  { title: "New orders", hint: "New paid orders appear here.", statuses: ["PLACED"] },
  { title: "Cooking", hint: "Orders you accept move here.", statuses: ["ACCEPTED", "PREPARING"] },
  { title: "Waiting for pickup", hint: "Finished orders wait here for a rider.", statuses: ["READY"] },
];

const waited = (iso: string, now: number) => {
  const minutes = Math.floor((now - Date.parse(iso)) / 60_000);
  return minutes < 1 ? "just now" : minutes < 90 ? `${minutes} min ago` : `${Math.round(minutes / 60)} h ago`;
};

function Ticket(props: { order: Order; place?: string; now: number; act: (status: OrderStatus, reason?: string) => Promise<void> }) {
  const { order, act } = props;
  const [busy, setBusy] = useState(false);
  const [refusing, setRefusing] = useState(false);
  const run = async (status: OrderStatus, reason?: string) => {
    setBusy(true);
    await act(status, reason);
    setBusy(false);
  };
  return (
    <li className="card animate-enter space-y-3 p-4">
      <div className="flex items-baseline justify-between gap-2">
        <OrderId id={order.id} />
        <span className="flex items-center gap-1 text-xs text-zinc-400">
          <Clock size={12} aria-hidden /> {waited(order.created_at, props.now)}
        </span>
      </div>
      {props.place && <p className="text-xs text-zinc-400">{props.place}</p>}
      <ul className="text-base text-zinc-100">
        {order.items.map((item) => (
          <li key={item.name}>
            <span className="num text-tomato">{item.quantity} x</span> {item.name}
          </li>
        ))}
      </ul>
      {order.status === "READY" ? (
        <Badge tone={order.rider_id ? "live" : "busy"}>
          <Bike size={13} aria-hidden /> {order.rider_id ? "Rider is coming" : "Finding a rider"}
        </Badge>
      ) : refusing ? (
        <div className="space-y-2">
          <p>Cancel this order? {money(order.total)} will be marked for refund.</p>
          <div className="flex gap-2">
            <Button disabled={busy} onClick={() => run("CANCELLED", "The restaurant could not make it")}>
              Cancel order
            </Button>
            <Button onClick={() => setRefusing(false)}>Keep it</Button>
          </div>
        </div>
      ) : (
        <div className="flex gap-2">
          <Button
            primary
            className="flex-1 py-2.5"
            disabled={busy}
            onClick={() => run(order.status === "PLACED" ? "ACCEPTED" : "READY")}
          >
            {order.status === "PLACED" ? "Accept" : "Food is ready"}
          </Button>
          <Button disabled={busy} onClick={() => setRefusing(true)}>
            Can't make it
          </Button>
        </div>
      )}
    </li>
  );
}

export function Kitchen(props: {
  owner: Actor;
  refreshes: number;
  restaurants: Restaurant[] | null;
  helping: boolean | null; // null outside the demo
  onHelp: (on: boolean) => void;
}) {
  const { owner } = props;
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [error, setError] = useState("");
  const now = useNow(10_000);

  const load = async () => {
    try {
      const lists = await Promise.all(
        COLUMNS.flatMap((c) => c.statuses).map((status) =>
          api<Order[]>(`/api/orders?limit=100&status=${status}`, { token: owner.token }),
        ),
      );
      // Unpaid orders are not the kitchen's business yet. Oldest first: cook in that order.
      setOrders(
        lists
          .flat()
          .filter((o) => o.payment_status === "PAID")
          .sort((a, b) => a.created_at.localeCompare(b.created_at)),
      );
      setError("");
    } catch (e) {
      setError(message(e));
    }
  };
  usePoll(load, 2500, `${owner.token}${props.refreshes}`);

  const act = (id: string) => async (status: OrderStatus, reason?: string) => {
    try {
      await post(`/api/orders/${id}/status`, owner.token, { status, reason });
    } catch (e) {
      setError(message(e));
      return;
    }
    await load();
  };

  if (!orders) return error ? <div className="p-4"><Notice tone="tomato">{error}</Notice></div> : <Skeleton label="Loading orders" blocks={6} className="grid gap-4 md:grid-cols-3" block="h-36" />;
  return (
    <div className="h-full space-y-4 overflow-y-auto p-4">
      {props.helping !== null && (
        <div className="card flex flex-wrap items-center gap-3 p-3">
          <ChefHat size={18} className="text-tomato" aria-hidden />
          <p className="flex-1">
            {props.helping
              ? "The demo helper cooks the orders you place. Take over to press the buttons yourself."
              : "You are running the kitchen."}
          </p>
          <Button onClick={() => props.onHelp(!props.helping)}>
            {props.helping ? "Take over" : "Let the helper cook"}
          </Button>
        </div>
      )}
      {error && <Notice tone="tomato">{error}</Notice>}
      <div className="grid items-start gap-4 md:grid-cols-3">
        {COLUMNS.map(({ title, hint, statuses }) => {
          const list = orders.filter((o) => statuses.includes(o.status));
          return (
            <section key={title} aria-label={title}>
              <h2 className="font-display mb-3 flex items-center gap-2 text-sm font-medium text-white">
                {title} <span className="num text-zinc-400">{list.length}</span>
              </h2>
              <ul className="space-y-3">
                {list.slice(0, SHOWN).map((order) => (
                  <Ticket
                    key={order.id}
                    order={order}
                    now={now}
                    place={props.restaurants?.find((r) => r.id === order.restaurant_id)?.name}
                    act={act(order.id)}
                  />
                ))}
              </ul>
              {list.length > SHOWN && <p className="mt-3 text-zinc-400">And {list.length - SHOWN} more</p>}
              {list.length === 0 && (
                <p className="rounded-2xl border border-dashed border-white/15 bg-white/[.03] p-8 text-center text-zinc-400">{hint}</p>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}
