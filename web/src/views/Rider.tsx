import { Bike, MapPin, Power, Store } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, message, post } from "../api";
import { CityMap, FitTo, PlaceMarker, type Point, RiderMarker, Route } from "../components/CityMap";
import { Button, Notice, OrderId, Ring, Skeleton } from "../components/ui";
import { useMyPosition } from "../helper";
import { useNow, usePoll, useStream } from "../hooks";
import { between, money, secondsUntil } from "../lib";
import type { Actor, Offer, Order, Restaurant } from "../types";

const DEMO_RIDE = 15_000;
type Spot = { lat: number; lng: number };

export function Rider(props: {
  rider: Actor;
  refreshes: number;
  demo: boolean;
  restaurants: Restaurant[] | null;
  online: boolean;
  onOnline: (online: boolean) => void;
}) {
  const { rider, online, demo } = props;
  const [offers, setOffers] = useState<Offer[]>([]);
  const [loaded, setLoaded] = useState<Order[] | null>(null);
  const trips = loaded ?? [];
  const [offline, setOffline] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const now = useNow();

  useStream(online ? `/api/riders/${rider.id}/offers/stream` : null, rider.token, {
    offers: (list: Offer[]) => setOffers(list),
  });

  const load = useCallback(async () => {
    try {
      const lists = await Promise.all(
        ["PICKED_UP", "READY"].map((s) => api<Order[]>(`/api/orders?status=${s}`, { token: rider.token })),
      );
      setLoaded(lists.flat());
      setOffline("");
    } catch (e) {
      setOffline(message(e));
    }
  }, [rider.token]);
  usePoll(load, 3000, `${rider.token}${props.refreshes}`);

  // Finish one delivery before collecting the next.
  const trip = trips[0];
  const kitchen = props.restaurants?.find((r) => r.id === trip?.restaurant_id);
  const home: Spot | null =
    trip && trip.delivery_lat !== null && trip.delivery_lng !== null
      ? { lat: trip.delivery_lat, lng: trip.delivery_lng }
      : null;
  const target = trip?.status === "PICKED_UP" ? home : kitchen;

  // In the demo you ride by yourself towards the next stop.
  const start = props.restaurants?.[0];
  const [leg, setLeg] = useState<{ from: Spot; at: number } | null>(null);
  const waiting: Spot | null = start ? { lat: start.lat + 0.0003, lng: start.lng + 0.0003 } : null;
  const pretend =
    demo && waiting
      ? leg && target
        ? between(leg.from, target, (now - leg.at) / DEMO_RIDE)
        : (leg?.from ?? waiting)
      : null;
  const { spot, problem } = useMyPosition(rider, online, pretend);
  const nextStop = trip ? `${trip.id}${trip.status}` : null;
  useEffect(() => {
    if (pretend) setLeg({ from: pretend, at: Date.now() });
    // Only when the next stop changes; the position itself moves all the time.
  }, [nextStop]);

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await work();
      await load();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  const toggle = () =>
    run(async () => {
      await api(`/api/riders/${rider.id}/availability`, {
        method: "PATCH",
        token: rider.token,
        body: { online: !online },
      });
      if (online) setOffers([]);
      props.onOnline(!online);
    });
  const answer = (offer: Offer, reply: "accept" | "decline") =>
    run(async () => {
      setOffers((all) => all.filter((o) => o.offer_id !== offer.offer_id));
      await post(`/api/riders/${rider.id}/offers/${offer.offer_id}/${reply}`, rider.token);
    });

  const offer = online ? offers.find((o) => secondsUntil(o.expires_at, now) > 0) : undefined;
  const me: Point | null = spot && (online || trip) ? [spot.lat, spot.lng] : null;
  const to: Point | null = target ? [target.lat, target.lng] : null;

  return (
    <div className="flex h-full flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
      <div className="w-full shrink-0 space-y-4 p-4 lg:w-[26rem] lg:overflow-y-auto">
        <div className="card flex items-center gap-3 p-4">
          <i className={`size-3 rounded-full ${online ? "animate-beat bg-live text-live" : "bg-zinc-500"}`} />
          <div className="flex-1">
            <p className="font-display text-sm font-medium text-white">{online ? "You are online" : "You are offline"}</p>
            <p className="text-zinc-400">
              {online ? "Nearby orders will show up here." : "Go online to receive orders."}
            </p>
          </div>
          <Button primary={!online} disabled={busy} onClick={toggle}>
            <Power size={15} aria-hidden /> {online ? "Go offline" : "Go online"}
          </Button>
        </div>
        {demo && !online && (
          <p className="text-zinc-400">
            While you are online, the demo helper leaves deliveries to you. Place an order at{" "}
            {start?.name} to get one.
          </p>
        )}
        {problem && <Notice tone="busy">{problem}</Notice>}
        {offline && <Notice tone="tomato">{offline}. Your deliveries may be out of date.</Notice>}
        {error && <Notice tone="tomato">{error}</Notice>}
        {!loaded && !offline && <Skeleton label="Loading your deliveries" blocks={1} className="px-0" block="h-32" />}

        {offer && (
          <section aria-label="New delivery" className="card animate-enter space-y-4 border-live/50 p-4 shadow-[0_0_50px_-12px_var(--color-live)]">
            <div className="flex items-center gap-4">
              <Ring
                left={secondsUntil(offer.expires_at, now)}
                total={(Date.parse(offer.expires_at) - Date.parse(offer.created_at)) / 1000}
              />
              <div className="space-y-1.5">
                <h2 className="text-lg font-semibold text-white">New delivery</h2>
                <p className="flex gap-2"><Store size={16} className="mt-0.5 shrink-0" aria-hidden /> {offer.restaurant.name}</p>
                <p className="flex gap-2"><MapPin size={16} className="mt-0.5 shrink-0" aria-hidden /> {offer.delivery_address}</p>
                <p className="num text-zinc-400">{offer.distance_m} m to pickup</p>
              </div>
            </div>
            <div className="flex gap-2">
              <Button primary className="flex-1 py-3 text-base" disabled={busy} onClick={() => answer(offer, "accept")}>
                Accept
              </Button>
              <Button className="py-3" disabled={busy} onClick={() => answer(offer, "decline")}>
                Decline
              </Button>
            </div>
          </section>
        )}

        {trip && (
          <section aria-label="Current delivery" className="card space-y-3 p-4">
            <p className="text-zinc-400">
              Order <OrderId id={trip.id} />, {money(trip.total)}, already paid
            </p>
            <h2 className="text-lg font-semibold text-white">
              {trip.status === "READY" ? `Collect from ${kitchen?.name ?? "the restaurant"}` : `Deliver to ${trip.delivery_address}`}
            </h2>
            <ul>
              {trip.items.map((i) => (
                <li key={i.name}><span className="num text-zinc-400">{i.quantity} x</span> {i.name}</li>
              ))}
            </ul>
            <Button
              primary
              className="w-full py-3 text-base"
              disabled={busy}
              onClick={() =>
                run(() =>
                  post(`/api/orders/${trip.id}/status`, rider.token, {
                    status: trip.status === "READY" ? "PICKED_UP" : "DELIVERED",
                  }),
                )
              }
            >
              {trip.status === "READY" ? "I have the food" : "Delivered"}
            </Button>
            {trips.length > 1 && <p className="text-zinc-400">{trips.length - 1} more after this one.</p>}
          </section>
        )}
        {loaded && online && !offer && !trip && (
          <div className="grid place-items-center gap-2 rounded-2xl border border-dashed border-white/15 bg-white/[.03] p-8 text-zinc-400">
            <Bike size={28} aria-hidden /> Waiting for an order nearby
          </div>
        )}
      </div>
      <div className="min-h-80 flex-1">
        <CityMap zoom={14}>
          <FitTo points={[me, to].filter((p): p is Point => p !== null)} focus={`${nextStop}${online}`} />
          {me && to && <Route points={[me, to]} color="#ffb347" />}
          {to && <PlaceMarker at={to} kind={trip?.status === "READY" ? "kitchen" : "home"} label="Next stop" />}
          {me && <RiderMarker at={me} status={trip ? "ON_DELIVERY" : "FREE"} large>You</RiderMarker>}
        </CityMap>
      </div>
    </div>
  );
}
