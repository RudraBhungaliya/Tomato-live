import type { ReactNode } from "react";
import type { StreamState } from "../hooks";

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
    ? "bg-tomato text-black hover:bg-[#ff6b6b]"
    : "border border-white/10 bg-white/5 text-zinc-100 hover:bg-white/10";
  return (
    <button
      type="button"
      className={`inline-flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${look} ${className}`}
      {...props}
    />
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
      <p className="font-medium text-zinc-200">{title}</p>
      <div className="max-w-xs text-zinc-400">{children}</div>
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
          style={{ transition: "stroke-dashoffset .25s linear, stroke .3s" }}
        />
      </svg>
      <div className="num absolute inset-0 grid place-content-center text-center">
        <span className="text-3xl font-semibold">{Math.max(0, Math.ceil(left))}</span>
        <span className="text-xs text-zinc-400">{left > 0 ? "seconds" : "expired"}</span>
      </div>
    </div>
  );
}
