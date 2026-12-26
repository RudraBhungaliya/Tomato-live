import { ArrowRight, ExternalLink } from "lucide-react";
import { type ReactNode, useState } from "react";
import { API_URL } from "../api";
import { Badge, Notice, Skeleton, type Tone } from "../components/ui";
import { usePoll } from "../hooks";
import type { Overview } from "../types";

interface Ready {
  status: string;
  checks: { postgres: string; redis: string };
}

function Card(props: { title: string; tone: Tone; state: string; children: ReactNode }) {
  return (
    <div className="card p-4">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-medium text-white">{props.title}</h3>
        <Badge tone={props.tone}>{props.state}</Badge>
      </div>
      <p className="mt-2 text-zinc-400">{props.children}</p>
    </div>
  );
}

const STAGES = [
  ["API", "READY and its outbox row commit together"],
  ["Outbox relay", "Publishes rows to stream:dispatch"],
  ["Dispatch worker", "Asks the nearest riders, retries, dead-letters"],
  ["Accept", "Locks order, rider, offer; one winner"],
  ["Reaper", "Expires offers and starts the next round"],
];

export function Health({ overview, refreshes }: { overview: Overview | null; refreshes: number }) {
  const [ready, setReady] = useState<Ready | null>(null);
  const [reachable, setReachable] = useState(true);
  usePoll(
    async () => {
      try {
        // 503 still carries a body that says which dependency is down.
        setReady(await (await fetch(`${API_URL}/health/ready`)).json());
        setReachable(true);
      } catch {
        setReachable(false);
      }
    },
    4000,
    refreshes,
  );

  const lost = <Notice tone="tomato">Cannot reach the server. Trying again every 4 seconds.</Notice>;
  if (!overview)
    return reachable ? (
      <Skeleton label="Waiting for the first update" blocks={6} className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" />
    ) : (
      <div className="p-4">{lost}</div>
    );
  const { system } = overview;
  const check = (value?: string): [Tone, string] =>
    !reachable ? ["tomato", "Unknown"] : value === "ok" ? ["live", "OK"] : ["tomato", value ?? "Checking"];
  const [pgTone, pgState] = check(ready?.checks.postgres);
  const [redisTone, redisState] = check(ready?.checks.redis);
  const count = (n: number, limit: number): Tone => (n > limit ? "busy" : "live");

  return (
    <div className="h-full space-y-6 overflow-y-auto p-4">
      {!reachable && lost}
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        <Card title="Postgres" tone={pgTone} state={pgState}>
          Orders, offers, payments and the audit log.
        </Card>
        <Card title="Redis" tone={redisTone} state={redisState}>
          Positions, streams, live updates and rate limits.
        </Card>
        <Card title="Dead letters" tone={system.dlq_depth ? "tomato" : "live"} state={String(system.dlq_depth)}>
          Dispatch jobs that failed five retries, in stream:dispatch:dlq.
        </Card>
        <Card title="Outbox backlog" tone={count(system.outbox_backlog, 50)} state={String(system.outbox_backlog)}>
          Rows due but not yet published. They wait here while Redis is down.
        </Card>
        <Card title="Dispatch backlog" tone={count(system.stream_backlog, 50)} state={String(system.stream_backlog)}>
          Jobs in stream:dispatch that no worker has finished.
        </Card>
        <Card
          title="Rate limiter"
          tone={system.rate_limiter === "ok" ? "live" : "busy"}
          state={system.rate_limiter === "ok" ? "Enforcing" : "Failing open"}
        >
          Sliding one-minute window per user, or per IP when signed out.
        </Card>
      </div>

      <section className="card p-4">
        <h2 className="font-display text-sm font-medium text-white">How an order finds a rider</h2>
        <ol className="mt-3 flex flex-col gap-2 lg:flex-row lg:items-stretch">
          {STAGES.map(([name, text], i) => (
            <li key={name} className="flex flex-1 items-center gap-2 max-lg:flex-col max-lg:items-stretch">
              <div className="h-full flex-1 rounded-xl border border-white/10 bg-black/30 p-3">
                <span className="num sunrise mb-2 grid size-7 place-items-center rounded-full text-xs font-semibold text-black">{i + 1}</span>
                <p className="text-zinc-100">{name}</p>
                <p className="mt-1 text-xs text-zinc-400">{text}</p>
              </div>
              {i < STAGES.length - 1 && (
                <ArrowRight size={14} className="shrink-0 text-zinc-500 max-lg:mx-auto max-lg:rotate-90" aria-hidden />
              )}
            </li>
          ))}
        </ol>
      </section>

      <nav aria-label="API links" className="flex flex-wrap gap-2">
        {[
          ["API docs", "/docs"],
          ["Metrics", "/metrics"],
          ["Readiness", "/health/ready"],
        ].map(([label, path]) => (
          <a
            key={path}
            href={API_URL + path}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-2 rounded-lg border border-white/10 bg-white/5 px-3 py-2 hover:bg-white/10"
          >
            {label} <ExternalLink size={14} aria-hidden />
          </a>
        ))}
      </nav>
    </div>
  );
}
