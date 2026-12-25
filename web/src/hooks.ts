import { useEffect, useRef, useState } from "react";
import { API_URL } from "./api";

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

/** State that survives a reload. `storage` is per tab (session) or per browser (local). */
export function useStored<T>(key: string, initial: T, storage: Storage = localStorage) {
  const [value, setValue] = useState<T>(() => {
    try {
      return JSON.parse(storage.getItem(key) ?? "null") ?? initial;
    } catch {
      return initial;
    }
  });
  useEffect(() => {
    try {
      storage.setItem(key, JSON.stringify(value));
    } catch {
      // Private windows may refuse; the app still works until the reload.
    }
  }, [key, value, storage]);
  return [value, setValue] as const;
}
