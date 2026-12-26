import {
  Activity,
  Bike,
  ChefHat,
  Check,
  FlaskConical,
  LogOut,
  type LucideIcon,
  MapPin,
  Radar,
  UtensilsCrossed,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, message } from "./api";
import { Boundary } from "./components/Boundary";
import { Cosmos, TomatoPlanet } from "./components/Cosmos";
import { SignIn } from "./components/SignIn";
import { Badge, Button, Empty, Notice, RefreshButton, StreamPill } from "./components/ui";
import { useDemoHelper } from "./helper";
import { useStored, useStream } from "./hooks";
import type { Actor, Actors, Order as OrderType, Overview, Restaurant } from "./types";
import { Health } from "./views/Health";
import { Kitchen } from "./views/Kitchen";
import { Lab } from "./views/Lab";
import { Order } from "./views/Order";
import { Rider } from "./views/Rider";
import { Tower } from "./views/Tower";
import { Track } from "./views/Track";

type Role = "CUSTOMER" | "RESTAURANT" | "RIDER" | "ADMIN";
const ROLES: [Role, string][] = [
  ["CUSTOMER", "Customer"],
  ["RESTAURANT", "Restaurant"],
  ["RIDER", "Rider"],
  ["ADMIN", "Operations"],
];
const VIEWS = [
  { id: "order", role: "CUSTOMER", label: "Order food", icon: UtensilsCrossed },
  { id: "track", role: "CUSTOMER", label: "My orders", icon: MapPin },
  { id: "kitchen", role: "RESTAURANT", label: "Kitchen", icon: ChefHat },
  { id: "rider", role: "RIDER", label: "Deliveries", icon: Bike },
  { id: "tower", role: "ADMIN", label: "Control tower", icon: Radar },
  { id: "lab", role: "ADMIN", label: "Dispatch lab", icon: FlaskConical },
  { id: "health", role: "ADMIN", label: "System health", icon: Activity },
] as const satisfies { id: string; role: Role; label: string; icon: LucideIcon }[];
type View = (typeof VIEWS)[number];

// The simulator moves riders 1 to 100. After those, every browser gets a crew of its own: nine
// helpers and you. Browsers sharing riders would answer each other's offers.
const SIMULATED = 100;
const HELPERS = 9;
const CREWS = 10;

const hashView = (): View | undefined => VIEWS.find((v) => `#${v.id}` === window.location.hash);
const go = (id: View["id"]) => {
  window.location.hash = id;
};

// What to see first, for someone with a few minutes.
const TOUR = [
  { id: "order", text: "Order a meal" },
  { id: "track", text: "Watch it arrive live" },
  { id: "tower", text: "See the whole city" },
  { id: "lab", text: "Race 20 riders" },
] as const satisfies { id: View["id"]; text: string }[];

function Tour({ done }: { done: string[] }) {
  const seen = TOUR.filter((stop) => done.includes(stop.id)).length;
  return (
    <section aria-label="Quick tour" className="card mt-auto hidden p-3 md:[@media(min-height:640px)]:block">
      <h2 className="flex justify-between text-xs font-medium text-white">
        Quick tour <span className="num text-zinc-400">{seen}/{TOUR.length}</span>
      </h2>
      <div className="mt-2 h-1 overflow-hidden rounded-full bg-white/10">
        <div className="sunrise h-full rounded-full transition-[width] duration-700" style={{ width: `${(seen / TOUR.length) * 100}%` }} />
      </div>
      <ol className="mt-2 -mx-1">
        {TOUR.map((stop, n) => (
          <li key={stop.id}>
            <a href={`#${stop.id}`} className="flex items-center gap-2 rounded-lg px-1 py-1.5 text-xs text-zinc-300 transition-colors hover:text-white">
              <span className={`num grid size-5 shrink-0 place-items-center rounded-full text-[10px] ${done.includes(stop.id) ? "bg-live text-black" : "bg-white/10 text-zinc-300"}`}>
                {done.includes(stop.id) ? <Check size={11} strokeWidth={3} aria-label="Seen" /> : n + 1}
              </span>
              {stop.text}
            </a>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Waking({ slow }: { slow: boolean }) {
  return (
    <div role="status" className="grid h-full place-content-center justify-items-center gap-3 p-6 text-center">
      <Cosmos calm={false} />
      <TomatoPlanet className="w-72 max-w-full" />
      <p className="font-display mt-4 text-xl font-medium text-white">Tomato Live</p>
      <p className="h-10 max-w-xs text-zinc-400">
        {slow
          ? "The server is waking up. This can take a minute after a quiet spell."
          : "Getting things ready"}
      </p>
    </div>
  );
}

export function App() {
  const [chosen, setChosen] = useState(hashView);
  const [actors, setActors] = useState<Actors | null>(null);
  const [user, setUser] = useStored<Actor | null>("tomato.user", null, sessionStorage);
  const [mode, setMode] = useState<"loading" | "demo" | "sign-in" | "error">("loading");
  const [error, setError] = useState("");
  const [overview, setOverview] = useState<Overview | null>(null);
  const [restaurants, setRestaurants] = useState<Restaurant[] | null>(null);
  const [orderId, setOrderId] = useState<string | null>(null);
  const [mine, setMine] = useStored<string[]>("tomato.orders", []);
  const [cooking, setCooking] = useStored("tomato.cooking", false, sessionStorage);
  const [riding, setRiding] = useStored("tomato.riding", false, sessionStorage);
  const [cruising, setCruising] = useState(false);
  const [refreshes, setRefreshes] = useState(0); // views reload whenever this changes
  const [slow, setSlow] = useState(false);
  const [notice, setNotice] = useState("");
  const [toured, setToured] = useStored<string[]>("tomato.tour", []);

  const start = useCallback(async () => {
    setMode("loading");
    try {
      const config = await api<{ eval_enabled: boolean }>("/api/ops/config");
      if (config.eval_enabled) {
        const all = await api<Actors>(`/api/eval/actors?riders=${SIMULATED + CREWS * (HELPERS + 1)}`);
        setActors(all);
        setRestaurants(all.restaurants);
        setMode("demo");
      } else {
        setRestaurants(await api<Restaurant[]>("/api/restaurants"));
        setMode("sign-in");
      }
    } catch (e) {
      setError(message(e));
      setMode("error");
    }
  }, []);
  useEffect(() => void start(), [start]);

  // Free hosting puts an idle server to sleep; say so instead of looking stuck.
  useEffect(() => {
    if (mode !== "loading") return setSlow(false);
    const timer = setTimeout(() => setSlow(true), 4000);
    return () => clearTimeout(timer);
  }, [mode]);

  useEffect(() => {
    const onHash = () => setChosen(hashView());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // A stop counts once you have been there; ordering and tracking need an order of your own.
  const here = chosen?.id ?? "order";
  const ordered = mine.length > 0;
  useEffect(() => {
    const visited = here === "order" || here === "track" ? ordered && ["order", ...(here === "track" ? ["track"] : [])] : [here];
    if (visited) setToured((all) => (visited.every((id) => all.includes(id)) ? all : [...new Set([...all, ...visited])]));
    document.title = `${VIEWS.find((v) => v.id === here)!.label} · Tomato Live`;
  }, [here, ordered, setToured]);

  // A saved session may have expired since; then ask again instead of failing everywhere.
  useEffect(() => {
    if (mode !== "sign-in" || !user) return;
    api("/api/auth/me", { token: user.token }).catch((e) => e.status === 401 && setUser(null));
  }, [mode, user, setUser]);

  const admin = actors?.admin ?? (user?.role === "ADMIN" ? user : undefined);
  const stream = useStream(admin ? "/api/ops/stream" : null, admin?.token, {
    overview: (data: Overview) => setOverview(data),
  });
  const online = overview?.online_riders ?? 0;

  const refresh = async () => {
    setRefreshes((n) => n + 1);
    setNotice("");
    try {
      const open = await api<Restaurant[]>("/api/restaurants?limit=100");
      // In the demo, keep to its own restaurants: automated tests add others.
      setRestaurants((known) => (actors ? open.filter((r) => known?.some((k) => k.id === r.id)) : open));
      if (admin) setOverview(await api<Overview>("/api/ops/overview", { token: admin.token }));
    } catch (e) {
      setNotice(message(e));
    }
  };

  const [crew] = useStored("tomato.crew", Math.floor(Math.random() * CREWS));
  const first = SIMULATED + crew * (HELPERS + 1);
  const helpers = useMemo(() => actors?.riders.slice(first, first + HELPERS) ?? [], [actors, first]);
  // The helper steps aside for whichever role you take over.
  const roles = { kitchen: !cooking, rider: !riding };
  useDemoHelper({ actors, riders: helpers, orderIds: mine, roles, cruising });

  const placed = (order: OrderType) => {
    setMine((ids) => [order.id, ...ids].slice(0, 20));
    openOrder(order.id);
  };
  const openOrder = (id: string) => {
    setOrderId(id);
    go("track");
  };

  if (mode === "loading") return <Waking slow={slow} />;
  if (mode === "error")
    return (
      <>
        <Cosmos calm={false} />
        <Empty title="We can't reach the kitchen">
          <p className="mb-4">{error}.</p>
          <Button primary onClick={start}>
            Try again
          </Button>
        </Empty>
      </>
    );
  if (mode === "sign-in" && !user)
    return (
      <>
        <Cosmos calm={false} />
        <SignIn onSignIn={setUser} />
      </>
    );

  const demo = actors !== null;
  const allowed = VIEWS.filter((v) => demo || v.role === user!.role);
  const view = allowed.find((v) => v.id === chosen?.id) ?? allowed[0]!;
  const me = (role: Role): Actor =>
    !actors
      ? user!
      : role === "CUSTOMER"
        ? actors.customer
        : role === "RESTAURANT"
          ? actors.restaurant
          : role === "RIDER"
            ? actors.riders[first + HELPERS]!
            : actors.admin;
  const surge = overview?.surge_multiplier ?? 1;

  return (
    <div className="flex h-full flex-col-reverse md:flex-row">
      <Cosmos calm={view.id === "tower" || view.id === "track" || view.id === "rider"} />
      <nav
        aria-label="Pages"
        className="flex shrink-0 justify-around border-t border-white/10 bg-base/60 md:w-56 md:flex-col md:justify-start md:gap-1 md:border-t-0 md:border-r md:p-3"
      >
        <a
          href="#order"
          className="hidden items-center gap-2 px-2 pt-1 pb-5 font-display text-[15px] font-medium text-white md:flex"
        >
          <img src="/favicon.svg" alt="" className="size-8 drop-shadow-[0_0_10px_var(--color-tomato)]" />
          Tomato Live
        </a>
        {allowed
          .filter((v) => v.role === view.role)
          .map(({ id, label, icon: Icon }) => (
            <a
              key={id}
              href={`#${id}`}
              aria-current={view.id === id ? "page" : undefined}
              className={`flex flex-1 flex-col items-center gap-1 rounded-xl px-3 py-2.5 text-xs transition-colors md:flex-none md:flex-row md:gap-2.5 md:text-sm ${
                view.id === id ? "bg-white/10 text-white shadow-[inset_0_0_0_1px_rgb(255_255_255/.1)] [&>svg]:text-solar" : "text-zinc-400 hover:bg-white/5 hover:text-zinc-100"
              }`}
            >
              <Icon size={18} aria-hidden />
              {label}
            </a>
          ))}
        {demo && <Tour done={toured} />}
      </nav>

      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <header className="flex min-h-13 shrink-0 items-center gap-3 border-b border-white/10 bg-base/50 px-3 py-2 md:px-4">
          <h1 className="font-display text-sm font-medium text-white max-md:sr-only">{view.label}</h1>
          <div className="flex flex-1 items-center justify-end gap-3 max-md:justify-between">
            {view.role === "ADMIN" && surge > 1 && <Badge tone="busy">Surge {surge.toFixed(1)}x</Badge>}
            {demo && view.role === "ADMIN" && overview && (cruising || online === 0) && (
              <Button primary={!cruising} className="py-1.5 text-xs max-md:hidden" onClick={() => setCruising(!cruising)}>
                {cruising ? "Send demo riders home" : `Bring ${HELPERS} demo riders online`}
              </Button>
            )}
            {view.role === "ADMIN" && (
              <span className="max-md:hidden">
                <StreamPill state={stream} />
              </span>
            )}
            <RefreshButton onClick={refresh} />
            {demo ? (
              <div
                role="group"
                aria-label="See the app as"
                className="flex rounded-xl border border-white/10 bg-white/5 p-0.5 max-md:w-full"
              >
                {ROLES.map(([role, label]) => (
                  <button
                    key={role}
                    type="button"
                    aria-pressed={view.role === role}
                    onClick={() => go(VIEWS.find((v) => v.role === role)!.id)}
                    className={`rounded-[10px] px-2.5 py-1.5 text-xs font-medium transition-colors max-md:flex-1 max-md:px-1 ${
                      view.role === role ? "sunrise text-black" : "text-zinc-300 hover:text-white"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            ) : (
              <>
                <span className="text-zinc-300">{user!.name}</span>
                <Button className="py-1.5 text-xs" onClick={() => setUser(null)}>
                  <LogOut size={14} aria-hidden /> Sign out
                </Button>
              </>
            )}
          </div>
        </header>
        {(notice || (view.role === "ADMIN" && stream === "RECONNECTING")) && (
          <div className="p-3">
            <Notice tone="tomato">
              {notice || "Live updates are interrupted. Reconnecting; the numbers below may be old."}
            </Notice>
          </div>
        )}
        <main className="min-h-0 flex-1">
          <Boundary key={view.id}>
            {view.id === "order" && (
              <Order customer={me("CUSTOMER")} demo={demo} restaurants={restaurants} overview={overview} onPlaced={placed} />
            )}
            {view.id === "track" && (
              <Track
                viewer={me("CUSTOMER")}
                admin={admin}
                mine={demo ? mine : null}
                refreshes={refreshes}
                restaurants={restaurants ?? []}
                orderId={orderId}
                onSelect={setOrderId}
              />
            )}
            {view.id === "kitchen" && (
              <Kitchen
                owner={me("RESTAURANT")}
                refreshes={refreshes}
                restaurants={restaurants}
                helping={demo ? !cooking : null}
                onHelp={(on) => setCooking(!on)}
              />
            )}
            {view.id === "tower" && <Tower overview={overview} onOpenOrder={openOrder} />}
            {view.id === "lab" &&
              (actors ? (
                <Lab
                  actors={actors}
                  refreshes={refreshes}
                  overview={overview}
                  driving={cruising}
                  onDrive={() => setCruising(true)}
                  onOpenOrder={openOrder}
                />
              ) : (
                <Empty title="The lab needs test accounts">
                  Start the API with EVAL_ENABLED=true. Never do that in production.
                </Empty>
              ))}
            {view.id === "health" && <Health overview={overview} refreshes={refreshes} />}
          </Boundary>
          {/* Stays mounted, so changing the page does not take you offline. */}
          {allowed.some((v) => v.id === "rider") && (
            <div className={view.id === "rider" ? "h-full" : "hidden"}>
              <Boundary>
                <Rider
                  rider={me("RIDER")}
                  refreshes={refreshes}
                  demo={demo}
                  restaurants={restaurants}
                  online={riding}
                  onOnline={setRiding}
                />
              </Boundary>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
