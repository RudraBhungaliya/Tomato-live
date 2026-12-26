import { Check, Copy, RefreshCw } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import type { StreamState } from "../hooks";
import { shortId } from "../lib";
import { TomatoPlanet } from "./Cosmos";

const TONES = {
  live: "bg-live/15 text-live border-live/30",
  busy: "bg-busy/15 text-busy border-busy/30",
  tomato: "bg-tomato/15 text-tomato border-tomato/30",
  batch: "bg-batch/15 text-batch border-batch/30",
  quiet: "bg-white/5 text-zinc-300 border-white/10",
};
export type Tone = keyof typeof TONES;

export const DOTS: Record<Tone, string> = {
  live: "bg-live",
  busy: "bg-busy",
  tomato: "bg-tomato",
  batch: "bg-batch",
  quiet: "bg-zinc-500",
};

export function Badge({ tone = "quiet", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium ${TONES[tone]}`}
    >
      {children}
    </span>
  );
}

const STREAM: Record<StreamState, [Tone, string]> = {
  CONNECTING: ["quiet", "CONNECTING"],
  LIVE: ["live", "LIVE SSE"],
  RECONNECTING: ["busy", "RECONNECTING"],
  ENDED: ["quiet", "FINISHED"],
};

export function StreamPill({ state }: { state: StreamState }) {
  const [tone, text] = STREAM[state];
  return (
    <span role="status">
      <Badge tone={tone}>
        <span
          className={`size-1.5 rounded-full bg-current ${state === "LIVE" ? "animate-beat" : ""}`}
        />
        {text}
      </Badge>
    </span>
  );
}

export function Button({
  primary,
  className = "",
  ...props
}: React.ComponentProps<"button"> & { primary?: boolean }) {
  const look = primary
    ? "sunrise text-black shadow-[0_6px_24px_-8px_var(--color-tomato)] enabled:hover:brightness-110 enabled:hover:shadow-[0_8px_32px_-6px_var(--color-tomato)]"
    : "border border-white/10 bg-white/5 text-zinc-100 enabled:hover:border-white/25 enabled:hover:bg-white/10";
  return (
    <button
      type="button"
      className={`inline-flex items-center justify-center gap-2 rounded-xl px-3 py-2 text-sm font-medium transition enabled:active:scale-[.97] disabled:cursor-not-allowed disabled:opacity-40 ${look} ${className}`}
      {...props}
    />
  );
}

/** The short order id; pressing it copies the full one. */
export function OrderId({ id }: { id: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state !== "copied") return;
    const timer = setTimeout(() => setState("idle"), 1500);
    return () => clearTimeout(timer);
  }, [state]);
  // Browsers refuse the clipboard on plain http; then show the id so it can be selected.
  if (state === "failed") return <code className="num break-all select-all">{id}</code>;
  return (
    <button
      type="button"
      title={`Copy order ID ${id}`}
      aria-label={state === "copied" ? "Order ID copied" : `Copy order ID ${shortId(id)}`}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(id);
          setState("copied");
        } catch {
          setState("failed");
        }
      }}
      className="num inline-flex items-center gap-1 rounded text-zinc-200 hover:text-white"
    >
      #{shortId(id)}
      {state === "copied" ? (
        <Check size={12} className="text-live" aria-hidden />
      ) : (
        <Copy size={12} className="text-zinc-400" aria-hidden />
      )}
    </button>
  );
}

export function RefreshButton({ onClick }: { onClick: () => void }) {
  const [turns, setTurns] = useState(0);
  return (
    <Button
      className="px-2.5 py-1.5 text-xs"
      aria-label="Refresh"
      onClick={() => {
        setTurns((n) => n + 1);
        onClick();
      }}
    >
      <RefreshCw
        size={14}
        aria-hidden
        style={{ transform: `rotate(${turns * 360}deg)`, transition: "transform .6s" }}
      />
      <span className="max-lg:hidden">Refresh</span>
    </Button>
  );
}

/** Placeholder blocks in the shape of what is loading. */
export function Skeleton({ label, blocks = 3, className = "", block = "h-20" }: {
  label: string;
  blocks?: number;
  className?: string;
  block?: string;
}) {
  return (
    <div role="status" className={`p-4 ${className}`}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: blocks }, (_, i) => (
        <div key={i} className={`animate-pulse rounded-xl bg-white/5 ${block}`} />
      ))}
    </div>
  );
}

export function Notice({ tone = "quiet", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <p
      role={tone === "tomato" ? "alert" : undefined}
      className={`rounded-lg border px-3 py-2 ${TONES[tone]}`}
    >
      {children}
    </p>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="grid h-full place-content-center gap-2 p-6 text-center">
      <TomatoPlanet className="mx-auto mb-4 w-56" />
      <p className="font-display text-lg font-medium text-white">{title}</p>
      <div className="mx-auto max-w-xs text-zinc-400">{children}</div>
    </div>
  );
}

export function Ring({ left, total }: { left: number; total: number }) {
  const length = 2 * Math.PI * 44;
  const share = Math.max(0, Math.min(1, left / total));
  const color = left <= 0 ? "#52525b" : left < 8 ? "var(--color-tomato)" : "var(--color-live)";
  return (
    <div className="relative size-32" role="timer" aria-label={`${Math.ceil(left)} seconds left`}>
      <svg viewBox="0 0 100 100" className="size-full -rotate-90">
        <circle cx="50" cy="50" r="44" fill="none" stroke="rgb(255 255 255 / .08)" strokeWidth="6" />
        <circle
          cx="50"
          cy="50"
          r="44"
          fill="none"
          stroke={color}
          strokeWidth="6"
          strokeLinecap="round"
          strokeDasharray={length}
          strokeDashoffset={length * (1 - share)}
          style={{ transition: "stroke-dashoffset .25s linear, stroke .3s", filter: `drop-shadow(0 0 5px ${color})` }}
        />
      </svg>
      <div className="num absolute inset-0 grid place-content-center text-center">
        <span className="text-3xl font-semibold">{Math.max(0, Math.ceil(left))}</span>
        <span className="text-xs text-zinc-400">{left > 0 ? "seconds" : "expired"}</span>
      </div>
    </div>
  );
}
