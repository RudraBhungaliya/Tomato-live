import { useEffect, useRef, useState } from "react";
import { API_URL, post } from "./api";
import type { Actor, Restaurant } from "./types";

export type StreamState = "CONNECTING" | "LIVE" | "RECONNECTING" | "ENDED";

/**
 * Subscribe to an SSE endpoint. The browser reconnects by itself and sends Last-Event-ID;
 * if the server refuses (an expired token, say) it gives up, so we retry more slowly.
 */
export function useStream(
  path: string | null,
  token: string | undefined,
  handlers: Record<string, (data: never) => void>,
): StreamState {
  const [state, setState] = useState<StreamState>("CONNECTING");
  const latest = useRef(handlers);
  latest.current = handlers;

  useEffect(() => {
    if (!path || !token) return;
    let source: EventSource;
    let retry: ReturnType<typeof setTimeout>;
    let closed = false;
    setState("CONNECTING");

    const connect = () => {
      source = new EventSource(`${API_URL}${path}?access_token=${encodeURIComponent(token)}`);
      source.onopen = () => setState("LIVE");
      source.onerror = () => {
        if (closed) return;
        setState("RECONNECTING");
        if (source.readyState === EventSource.CLOSED) retry = setTimeout(connect, 5000);
      };
      for (const name of Object.keys(latest.current)) {
        source.addEventListener(name, (event) => {
          latest.current[name]?.(JSON.parse((event as MessageEvent).data) as never);
        });
      }
      source.addEventListener("end", () => {
        closed = true;
        source.close();
        setState("ENDED");
      });
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(retry);
      source.close();
    };
  }, [path, token]);

  return state;
}

/** Current time, refreshed every `ms`. Drives countdowns. */
export function useNow(ms = 250): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(timer);
  }, [ms]);
  return now;
}

/** Call `load` now and every `ms`, never overlapping. Restarts when `key` changes. */
export function usePoll(load: () => Promise<void>, ms: number, key: unknown): void {
  const latest = useRef(load);
  latest.current = load;
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let stopped = false;
    const tick = async () => {
      await latest.current().catch(() => {}); // each loader reports its own errors
      if (!stopped) timer = setTimeout(tick, ms);
    };
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [ms, key]);
}

/** Drives a few riders around the kitchens from this tab, for when the simulator is off. */
export function useDemoRiders(riders: Actor[], kitchens: Restaurant[], active: boolean): void {
  useEffect(() => {
    if (!active || kitchens.length === 0) return;
    const spots = riders.map((rider, n) => {
      const home = kitchens[0]!; // near the kitchen the lab orders from
      const angle = (n / riders.length) * 2 * Math.PI;
      const reach = 0.004 + 0.002 * (n % 4);
      return {
        rider,
        lat: home.lat + Math.sin(angle) * reach,
        lng: home.lng + Math.cos(angle) * reach,
        turn: angle,
      };
    });
    const ping = () => {
      for (const spot of spots) {
        spot.turn += (Math.random() - 0.5) * 0.8;
        spot.lat += Math.sin(spot.turn) * 0.0002;
        spot.lng += Math.cos(spot.turn) * 0.0002;
        post(`/api/riders/${spot.rider.id}/location`, spot.rider.token, {
          lat: spot.lat,
          lng: spot.lng,
        }).catch(() => {}); // a missed ping only makes the rider look stale for a moment
      }
    };
    ping();
    const timer = setInterval(ping, 3000);
    return () => clearInterval(timer);
  }, [active, riders, kitchens]);
}
