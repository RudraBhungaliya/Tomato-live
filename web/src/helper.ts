import { useCallback, useEffect, useRef, useState } from "react";
import { api, message, post } from "./api";
import { usePoll } from "./hooks";
import { between, isOver } from "./lib";
import type { Actor, Actors, Offer, Order } from "./types";

/**
 * The demo helper plays the people you are not: the kitchen and the riders for orders placed in
 * this browser. It only uses the public API with the test accounts, like real people would.
 */

const TICK = 1500;
const COOKING = { accept: 3_000, ready: 7_000 };
const RIDE = { toKitchen: 8_000, toCustomer: 30_000 };
const PER_ORDER = 3; // one dispatch round
const GRACE = 6_000; // two browsers may still share a crew; let the other one answer first
const REACHABLE = 65_000; // dispatch still sees a rider for a minute after the last ping

type Spot = { lat: number; lng: number };
type Leg = { from: Spot; to: Spot; start: number; ms: number };

export interface Roles {
  kitchen: boolean;
  rider: boolean;
}

export function useDemoHelper(options: {
  actors: Actors | null;
  riders: Actor[];
  orderIds: string[];
  roles: Roles;
  cruising: boolean;
}): void {
  const { actors, riders, orderIds, roles, cruising } = options;
  const spots = useRef(new Map<string, Spot>());
  const pinged = useRef(new Map<string, number>());
  const legs = useRef(new Map<string, Leg>()); // by order id
  const seen = useRef(new Map<string, { status: string; at: number }>());
  const finished = useRef(new Set<string>());
  const owners = useRef(new Map<string, string>()); // order -> its rider, so nobody is double-booked

  const ping = useCallback((rider: Actor, spot: Spot) => {
    spots.current.set(rider.id, spot);
    pinged.current.set(rider.id, Date.now());
    // A missed ping only makes the rider look stale for a moment.
    post(`/api/riders/${rider.id}/location`, rider.token, spot).catch(() => {});
  }, []);

  /** Move along the leg; true on arrival. */
  const travel = (key: string, rider: Actor, to: Spot, ms: number, start: Spot) => {
    let leg = legs.current.get(key);
    if (!leg) {
      leg = { from: spots.current.get(rider.id) ?? start, to, start: Date.now(), ms };
      legs.current.set(key, leg);
    }
    const share = (Date.now() - leg.start) / leg.ms;
    ping(rider, between(leg.from, leg.to, share));
    return share >= 1;
  };

  const advance = async (id: string, busy: Set<string>) => {
    if (!actors) return;
    const order = await api<Order>(`/api/orders/${id}`, { token: actors.customer.token });
    if (isOver(order.status)) {
      finished.current.add(id);
      owners.current.delete(id);
      return;
    }
    const kitchen = actors.restaurants.find((r) => r.id === order.restaurant_id);
    if (!kitchen || order.payment_status !== "PAID") return;

    const last = seen.current.get(id);
    if (last?.status !== order.status) seen.current.set(id, { status: order.status, at: Date.now() });
    const waited = last?.status === order.status ? Date.now() - last.at : 0;
    const setStatus = (status: string, by: Actor) =>
      post(`/api/orders/${id}/status`, by.token, { status });

    if (roles.kitchen) {
      if (order.status === "PLACED" && waited > COOKING.accept)
        await setStatus("ACCEPTED", actors.restaurant);
      if (["ACCEPTED", "PREPARING"].includes(order.status) && waited > COOKING.ready)
        await setStatus("READY", actors.restaurant);
    }

    if (!order.rider_id) {
      if (!roles.rider || order.status === "PLACED") return;
      // Wait just outside, so that dispatch finds these riders first.
      const free = riders.filter((r) => !busy.has(r.id)).slice(0, PER_ORDER);
      free.forEach((rider, n) => {
        busy.add(rider.id);
        ping(rider, { lat: kitchen.lat + 0.0006 * (n + 1), lng: kitchen.lng + 0.0004 * (n - 1) });
      });
      if (order.status !== "READY" || waited < 2_500) return;
      for (const rider of free) {
        const { offers } = await api<{ offers: Offer[] }>(`/api/riders/${rider.id}/offers`, { token: rider.token });
        const offer = offers.find((o) => o.order_id === id);
        if (offer) return void (await post(`/api/riders/${rider.id}/offers/${offer.offer_id}/accept`, rider.token));
      }
      return;
    }

    const rider = riders.find((r) => r.id === order.rider_id);
    if (!rider) return; // someone else took it
    owners.current.set(id, rider.id);
    if (order.status === "READY") {
      if (travel(`${id}:kitchen`, rider, kitchen, RIDE.toKitchen, kitchen))
        await setStatus("PICKED_UP", rider);
    } else if (order.status === "PICKED_UP") {
      const home =
        order.delivery_lat === null || order.delivery_lng === null
          ? kitchen
          : { lat: order.delivery_lat, lng: order.delivery_lng };
      if (travel(`${id}:home`, rider, home, RIDE.toCustomer, kitchen))
        await setStatus("DELIVERED", rider);
    }
  };

  /** Refuse other people's orders early; ignoring them would hold those up for 30 seconds. */
  const declineOthers = async (rider: Actor) => {
    const { offers } = await api<{ offers: Offer[] }>(`/api/riders/${rider.id}/offers`, { token: rider.token });
    const foreign = offers.filter(
      (o) => !orderIds.includes(o.order_id) && Date.now() - Date.parse(o.created_at) > GRACE,
    );
    for (const offer of foreign)
      await post(`/api/riders/${rider.id}/offers/${offer.offer_id}/decline`, rider.token);
  };

  usePoll(
    async () => {
      const open = orderIds.filter((id) => !finished.current.has(id)).slice(0, PER_ORDER);
      const busy = new Set(owners.current.values());
      for (const id of open) {
        // Someone acting by hand at the same moment gives a harmless 409; look again next time.
        await advance(id, busy).catch(() => {});
      }
      if (!cruising) {
        const reachable = riders.filter((r) => Date.now() - (pinged.current.get(r.id) ?? 0) < REACHABLE);
        await Promise.all(reachable.map((r) => declineOthers(r).catch(() => {})));
      }
      if (cruising && actors) {
        riders.forEach((rider, n) => {
          if (busy.has(rider.id)) return;
          const home = actors.restaurants[0]!;
          const angle = (n / riders.length) * 2 * Math.PI;
          const reach = 0.004 + 0.002 * (n % 4);
          const at = spots.current.get(rider.id) ?? {
            lat: home.lat + Math.sin(angle) * reach,
            lng: home.lng + Math.cos(angle) * reach,
          };
          const turn = angle + Date.now() / 20_000;
          ping(rider, { lat: at.lat + Math.sin(turn) * 0.0001, lng: at.lng + Math.cos(turn) * 0.0001 });
        });
      }
    },
    TICK,
    `${orderIds.join()}${roles.kitchen}${roles.rider}${cruising}${riders.length}`,
  );
}

/** Pings while a person plays the rider: real GPS when signed in, a pretend position in the demo. */
export function useMyPosition(rider: Actor, online: boolean, pretend: Spot | null) {
  const [spot, setSpot] = useState<Spot | null>(null);
  const [problem, setProblem] = useState("");
  const [unsent, setUnsent] = useState("");
  const latest = useRef<Spot | null>(null);
  latest.current = pretend ?? spot;

  useEffect(() => {
    if (!online || pretend) return;
    if (!navigator.geolocation) return setProblem("This browser cannot share your location.");
    const watch = navigator.geolocation.watchPosition(
      ({ coords }) => {
        setProblem("");
        setSpot({ lat: coords.latitude, lng: coords.longitude });
      },
      () => setProblem("Allow location access so that nearby orders can reach you."),
      { enableHighAccuracy: true },
    );
    return () => navigator.geolocation.clearWatch(watch);
  }, [online, pretend !== null]);

  usePoll(
    async () => {
      if (!online || !latest.current) return;
      try {
        await post(`/api/riders/${rider.id}/location`, rider.token, latest.current);
        setUnsent("");
      } catch (e) {
        setUnsent(`${message(e)}. Orders cannot find you until this is back.`);
      }
    },
    2500,
    `${rider.id}${online}`,
  );
  return { spot: pretend ?? spot, problem: problem || unsent };
}
