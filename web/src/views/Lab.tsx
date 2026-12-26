import { Flag, PackagePlus, TimerOff, Trophy } from "lucide-react";
import { useState } from "react";
import { ApiError, api, message, post } from "../api";
import { Badge, Button, DOTS, Notice, OrderId, Ring, type Tone } from "../components/ui";
import { useNow, usePoll } from "../hooks";
import { clock, describeEvent, riderName, secondsUntil } from "../lib";
import type { Actors, Offer, Order, OrderEvent, Overview, RaceResult } from "../types";

type Result = { tone: Tone; status: number; text: string; body?: unknown };

/** Everything between "place order" and "looking for a rider", through the public API. */
async function createReadyOrder(actors: Actors, onStep: (text: string) => void): Promise<Order> {
  const kitchen = actors.restaurants[0]!;
  onStep("Placing the order");
  const order = await post<Order>("/api/orders", actors.customer.token, {
    restaurant_id: kitchen.id,
    items: [{ menu_item_id: kitchen.menu[0]!.id, quantity: 1 }],
    delivery_address: "Lab order",
    delivery_lat: kitchen.lat + 0.012,
    delivery_lng: kitchen.lng + 0.01,
  });
  onStep("Sending a signed payment webhook");
  await post(`/api/eval/orders/${order.id}/pay`);
  onStep("Kitchen accepts and marks it ready");
  await post(`/api/orders/${order.id}/status`, actors.restaurant.token, { status: "ACCEPTED" });
  return post(`/api/orders/${order.id}/status`, actors.restaurant.token, { status: "READY" });
}

function TimeoutLab(props: {
  actors: Actors;
  refreshes: number;
  overview: Overview | null;
  driving: boolean;
  onDrive: () => void;
  onOpenOrder: (id: string) => void;
}) {
  const { actors, overview } = props;
  const [orderId, setOrderId] = useState<string | null>(null);
  const [step, setStep] = useState("");
  const [lost, setLost] = useState("");
  const [busy, setBusy] = useState(false);
  const [offer, setOffer] = useState<Offer | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [events, setEvents] = useState<OrderEvent[]>([]);
  const [order, setOrder] = useState<Order | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const now = useNow();

  const asked = overview?.offers.filter((o) => o.order_id === orderId) ?? [];
  const riderId = asked.some((o) => o.rider_id === picked) ? picked : (asked[0]?.rider_id ?? null);
  // The offer's own rider: `riderId` changes first, and its offer arrives with the next poll.
  const rider = actors.riders.find((r) => r.id === offer?.rider_id);
  const names = new Map(actors.riders.map((r) => [r.id, riderName(r.name)]));

  usePoll(
    async () => {
      if (!orderId) return;
      try {
        const token = actors.admin.token;
        setOrder(await api<Order>(`/api/orders/${orderId}`, { token }));
        setEvents(await api<OrderEvent[]>(`/api/orders/${orderId}/timeline`, { token }));
        const current = actors.riders.find((r) => r.id === riderId);
        if (!current) return setLost("");
        const { offers: open } = await api<{ offers: Offer[] }>(`/api/riders/${current.id}/offers`, { token: current.token });
        const mine = open.find((o) => o.order_id === orderId);
        if (mine) setOffer(mine); // an expired one stays on screen, so it can be accepted late
        setLost("");
      } catch (e) {
        setLost(message(e));
      }
    },
    1000,
    `${orderId}${riderId}${props.refreshes}`,
  );

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    try {
      await work();
    } catch (e) {
      setResult({ tone: "tomato", status: e instanceof ApiError ? e.status : 0, text: message(e) });
    } finally {
      setBusy(false);
      setStep("");
    }
  };

  const create = () =>
    run(async () => {
      setResult(null);
      setOffer(null);
      setEvents([]);
      setOrder(null);
      setOrderId(null);
      if (!overview?.online_riders) props.onDrive();
      setOrderId((await createReadyOrder(actors, setStep)).id);
    });

  const accept = async () => {
    if (!offer || !rider) return;
    try {
      await post(`/api/riders/${rider.id}/offers/${offer.offer_id}/accept`, rider.token);
      setResult({ tone: "live", status: 200, text: `${names.get(rider.id)} has the order.` });
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      setResult({ tone: "tomato", status: e.status, text: `${e.code}: ${e.message}`, body: e.body });
    }
  };
  const acceptLate = () =>
    run(async () => {
      await post(`/api/eval/orders/${orderId}/expire-offers`);
      setOffer((o) => o && { ...o, expires_at: new Date().toISOString() });
      await accept();
    });
  const cancel = () =>
    run(async () => {
      await post(`/api/orders/${orderId}/cancel`, actors.admin.token, { reason: "Lab finished" });
      setResult({ tone: "quiet", status: 200, text: "Order cancelled and its rider released." });
    });

  const left = offer ? secondsUntil(offer.expires_at, now) : 0;
  const total = offer ? (Date.parse(offer.expires_at) - Date.parse(offer.created_at)) / 1000 : 30;
  const settled = order?.rider_id != null || order?.status === "CANCELLED";
  const story = events.filter((e) => /^(OFFER_|DISPATCH_|BATCH_|ORDER_READY|ORDER_CANCELLED)/.test(e.type));

  return (
    <section className="card flex flex-col gap-4 p-5">
      <div>
        <h2 className="font-display text-base font-medium text-white">Offer timeout</h2>
        <p className="mt-1 text-zinc-400">
          Each round asks the three nearest riders. Accept in time, or let it run out and watch the
          next three get asked.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button primary={!orderId || settled} disabled={busy} onClick={create}>
          <PackagePlus size={16} aria-hidden />
          {orderId ? "New test order" : "Create a test order"}
        </Button>
        {orderId && (
          <>
            <OrderId id={orderId} />
            <Button onClick={() => props.onOpenOrder(orderId)}>Track it</Button>
          </>
        )}
        {orderId && order && !["CANCELLED", "DELIVERED", "PICKED_UP"].includes(order.status) && (
          <Button disabled={busy} onClick={cancel}>Cancel order</Button>
        )}
        <span role="status" className="text-zinc-400">{step}</span>
      </div>

      {orderId && (
        <div className="flex flex-wrap items-center gap-6 rounded-xl border border-white/10 bg-black/30 p-5">
          <Ring left={settled ? 0 : left} total={total} />
          <div className="min-w-52 flex-1 space-y-3">
            {offer && rider ? (
              <>
                <p className="text-zinc-300">
                  Offer to <strong className="font-medium text-white">{names.get(rider.id)}</strong>,{" "}
                  <span className="num">{offer.distance_m}</span> m from {offer.restaurant.name}
                </p>
                {asked.length > 1 && (
                  <div className="flex flex-wrap gap-1.5" role="group" aria-label="Riders asked this round">
                    {asked.map((o) => (
                      <Button
                        key={o.id}
                        aria-pressed={o.rider_id === rider.id}
                        className={`px-2.5 py-1 text-xs ${o.rider_id === rider.id ? "border-live/60" : ""}`}
                        onClick={() => setPicked(o.rider_id)}
                      >
                        {names.get(o.rider_id) ?? "Rider"}
                      </Button>
                    ))}
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  <Button primary disabled={busy || settled} onClick={() => run(accept)}>
                    Accept offer
                  </Button>
                  <Button disabled={busy || settled || asked.length === 0} onClick={acceptLate}>
                    <TimerOff size={16} aria-hidden /> Simulate late accept
                  </Button>
                </div>
              </>
            ) : (
              <p className="text-zinc-400">Looking for riders nearby</p>
            )}
          </div>
        </div>
      )}

      {result && (
        <div className="animate-enter space-y-2">
          <Notice tone={result.tone}>
            {result.status > 0 && <strong className="num mr-2">{result.status}</strong>}
            {result.text}
          </Notice>
          {result.body != null && (
            <pre className="num overflow-auto rounded-lg border border-white/10 bg-black/30 p-3 text-xs text-zinc-400">
              {JSON.stringify(result.body, null, 2)}
            </pre>
          )}
        </div>
      )}

      {lost && <Notice tone="tomato">{lost}. Trying again every second.</Notice>}

      {story.length > 0 && (
        <ol aria-label="Dispatch history" className="space-y-2 border-t border-white/10 pt-4">
          {story.map((event) => {
            const { label, tone, detail } = describeEvent(event);
            return (
              <li key={event.id} className="flex animate-enter items-baseline gap-3">
                <i className={`size-2 shrink-0 rounded-full ${DOTS[tone]}`} />
                <span className="num text-xs text-zinc-400">{clock(event.created_at)}</span>
                <span className="text-zinc-100">{label}</span>
                <span className="truncate text-zinc-400">{detail}</span>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

function RaceLab() {
  const [result, setResult] = useState<RaceResult | null>(null);
  const [round, setRound] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const fire = async () => {
    setBusy(true);
    setError("");
    try {
      setResult(await post<RaceResult>("/api/eval/race?riders=20"));
      setRound((n) => n + 1);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  const winner = result?.racers.find((r) => r.status === 200);

  return (
    <section className="card flex flex-col gap-4 self-start p-5">
      <div>
        <h2 className="font-display text-base font-medium text-white">20-rider race</h2>
        <p className="mt-1 text-zinc-400">
          One order is offered to 20 riders and all of them call the accept endpoint at the same
          moment.
        </p>
      </div>
      <Button primary disabled={busy} onClick={fire} className="self-start">
        <Flag size={16} aria-hidden />
        {busy ? "Racing" : result ? "Race again" : "Fire 20-rider race"}
      </Button>
      {error && <Notice tone="tomato">{error}</Notice>}
      {result && winner && (
        <div key={round} className="space-y-4">
          <div className="grid grid-cols-10 gap-1.5">
            {result.racers.map((racer, i) => (
              <div
                key={racer.rider}
                title={`${racer.rider}: ${racer.status} ${racer.code}, ${racer.ms} ms`}
                style={{ animationDelay: `${i * 25}ms`, animationFillMode: "backwards" }}
                className={`num grid h-12 animate-enter place-items-center rounded-md text-xs ${
                  racer.status === 200
                    ? "bg-live font-semibold text-black shadow-[0_0_24px_var(--color-live)]"
                    : "border border-tomato/30 bg-tomato/10 text-tomato"
                }`}
              >
                {racer.status}
              </div>
            ))}
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="rounded-lg border border-live/30 bg-live/10 p-3">
              <p className="num text-4xl font-semibold text-live">{result.winners}</p>
              <p className="text-zinc-300">winner, 200 OK</p>
            </div>
            <div className="rounded-lg border border-tomato/30 bg-tomato/10 p-3">
              <p className="num text-4xl font-semibold text-tomato">{result.blocked}</p>
              <p className="text-zinc-300">blocked, 409 Conflict</p>
            </div>
          </div>
          <p className="flex items-center gap-2 text-zinc-200">
            <Trophy size={16} className="shrink-0 text-live" aria-hidden />
            {winner.rider.replace("Race ", "")} won. All {result.racers.length} answered within{" "}
            {Math.ceil(result.total_ms)} ms.
          </p>
          <p className="text-zinc-400">
            Accepted offers in Postgres for this order:{" "}
            <Badge tone={result.accepted_rows_in_database === 1 ? "live" : "tomato"}>
              <span className="num">{result.accepted_rows_in_database}</span>
            </Badge>
          </p>
          <p className="text-xs text-zinc-400">
            The API sends the 20 requests to itself, because a browser would queue all but six.
          </p>
        </div>
      )}
    </section>
  );
}

export function Lab(props: React.ComponentProps<typeof TimeoutLab>) {
  return (
    <div className="grid h-full content-start gap-4 overflow-y-auto p-4 xl:grid-cols-[3fr_2fr]">
      <TimeoutLab {...props} />
      <RaceLab />
    </div>
  );
}
