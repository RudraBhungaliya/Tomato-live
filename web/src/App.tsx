import { Activity, FlaskConical, MapPin, Radar } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, message, post } from "./api";
import { Boundary } from "./components/Boundary";
import { SignIn } from "./components/SignIn";
import { Badge, Button, Empty, StreamPill } from "./components/ui";
import { useDemoRiders, useStream } from "./hooks";
import type { Actor, Actors, Overview } from "./types";
import { Health } from "./views/Health";
import { Lab } from "./views/Lab";
import { Tower } from "./views/Tower";
import { Track } from "./views/Track";

const VIEWS = [
  { id: "tower", label: "Control tower", icon: Radar },
  { id: "track", label: "Live tracking", icon: MapPin },
  { id: "lab", label: "Dispatch lab", icon: FlaskConical },
  { id: "health", label: "System health", icon: Activity },
] as const;
type View = (typeof VIEWS)[number]["id"];

const DEMO_RIDERS = 9; // enough for three rounds of three
const NO_RIDERS: Actor[] = [];

const viewFromHash = (): View =>
  VIEWS.find((v) => `#${v.id}` === window.location.hash)?.id ?? "tower";

export function App() {
  const [view, setView] = useState<View>(viewFromHash);
  const [actors, setActors] = useState<Actors | null>(null);
  const [user, setUser] = useState<Actor | null>(null);
  const [mode, setMode] = useState<"loading" | "demo" | "sign-in" | "error">("loading");
  const [error, setError] = useState("");
  const [overview, setOverview] = useState<Overview | null>(null);
  const [orderId, setOrderId] = useState<string | null>(null);
  const [driving, setDriving] = useState(false);

  const start = useCallback(async () => {
    setMode("loading");
    try {
      const config = await api<{ eval_enabled: boolean }>("/api/ops/config");
      if (config.eval_enabled) setActors(await post<Actors>("/api/eval/actors?riders=100"));
      setMode(config.eval_enabled ? "demo" : "sign-in");
    } catch (e) {
      setError(message(e));
      setMode("error");
    }
  }, []);
  useEffect(() => void start(), [start]);

  useEffect(() => {
    const onHash = () => setView(viewFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const admin = actors?.admin ?? (user?.role === "ADMIN" ? user : undefined);
  const stream = useStream(admin ? "/api/ops/stream" : null, admin?.token, {
    overview: (data: Overview) => setOverview(data),
  });

  // The simulator moves the same riders, so step aside as soon as it is running.
  const online = overview?.online_riders ?? 0;
  useEffect(() => {
    if (online > DEMO_RIDERS) setDriving(false);
  }, [online]);
  const [demoRiders, setDemoRiders] = useState<Actor[]>(NO_RIDERS);
  useEffect(() => setDemoRiders(actors?.riders.slice(0, DEMO_RIDERS) ?? NO_RIDERS), [actors]);
  useDemoRiders(demoRiders, actors?.restaurants ?? [], driving);

  const go = (next: View) => {
    window.location.hash = next;
  };
  const openOrder = (id: string) => {
    setOrderId(id);
    go("track");
  };

  if (mode === "loading") return <Empty title="Connecting to the API" />;
  if (mode === "error")
    return (
      <Empty title="The API is not answering">
        <p className="mb-4">{error}. Start it with docker compose up.</p>
        <Button primary onClick={start}>
          Try again
        </Button>
      </Empty>
    );
  if (mode === "sign-in" && !user) return <SignIn onSignIn={setUser} />;

  const viewer = actors?.customer ?? user!;
  const surge = overview?.surge_multiplier ?? 1;
  const needsAdmin = (
    <Empty title="Sign in as an admin">This view shows every rider and order.</Empty>
  );

  return (
    <div className="flex h-full flex-col-reverse md:flex-row">
      <nav
        aria-label="Views"
        className="flex shrink-0 justify-around border-t border-white/10 bg-base md:w-52 md:flex-col md:justify-start md:gap-1 md:border-t-0 md:border-r md:p-3"
      >
        <p className="hidden items-center gap-2 px-2 pt-1 pb-5 text-base font-semibold text-white md:flex">
          <img src="/favicon.svg" alt="" className="size-6" />
          Tomato Live
        </p>
        {VIEWS.map(({ id, label, icon: Icon }) => (
          <a
            key={id}
            href={`#${id}`}
            aria-current={view === id ? "page" : undefined}
            className={`flex flex-col items-center gap-1 rounded-lg px-3 py-2 text-xs transition-colors md:flex-row md:gap-2.5 md:text-sm ${
              view === id ? "bg-white/10 text-white" : "text-zinc-400 hover:text-zinc-100"
            }`}
          >
            <Icon size={17} aria-hidden />
            {label}
          </a>
        ))}
      </nav>

      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <header className="flex h-13 shrink-0 items-center gap-3 border-b border-white/10 px-4">
          <h1 className="mr-auto font-medium text-white">
            {VIEWS.find((v) => v.id === view)!.label}
          </h1>
          {surge > 1 && <Badge tone="busy">Surge {surge.toFixed(1)}x</Badge>}
          {actors && (driving || online === 0) && overview && (
            <Button className="py-1.5 text-xs" onClick={() => setDriving(!driving)}>
              {driving ? "Send demo riders home" : `Bring ${DEMO_RIDERS} demo riders online`}
            </Button>
          )}
          {admin && <StreamPill state={stream} />}
        </header>
        <main className="min-h-0 flex-1">
          <Boundary key={view}>
          {view === "tower" &&
            (admin ? <Tower overview={overview} onOpenOrder={openOrder} /> : needsAdmin)}
          {view === "track" && (
            <Track
              viewer={viewer}
              admin={admin}
              restaurants={overview?.restaurants ?? actors?.restaurants}
              orderId={orderId}
              onSelect={setOrderId}
            />
          )}
          {view === "lab" &&
            (actors ? (
              <Lab
                actors={actors}
                overview={overview}
                driving={driving}
                onDrive={() => setDriving(true)}
                onOpenOrder={openOrder}
              />
            ) : (
              <Empty title="The lab needs test accounts">
                Start the API with EVAL_ENABLED=true. Never do that in production.
              </Empty>
            ))}
          {view === "health" && (admin ? <Health overview={overview} /> : needsAdmin)}
          </Boundary>
        </main>
      </div>
    </div>
  );
}
