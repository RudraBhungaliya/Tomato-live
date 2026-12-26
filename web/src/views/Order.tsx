import {
  ArrowLeft,
  Coffee,
  CookingPot,
  Croissant,
  CupSoda,
  IceCreamCone,
  LocateFixed,
  type LucideIcon,
  Minus,
  Flame,
  Pizza,
  Plus,
  ShoppingBag,
  Soup,
  Star,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, message, post } from "../api";
import { CityMap, FitTo, PickPoint, PlaceMarker, type Point, Route } from "../components/CityMap";
import { TomatoPlanet, World } from "../components/Cosmos";
import { Button, Empty, Notice, Skeleton } from "../components/ui";
import { useStored } from "../hooks";
import { distanceKm, money } from "../lib";
import type { Actor, Kitchen, MenuItem, Order as OrderType, Overview, Restaurant } from "../types";

const MAX_KM = 8;

const DISHES: [RegExp, LucideIcon, string][] = [
  [/pizza/i, Pizza, "#ff7a59"],
  [/coffee/i, Coffee, "#d9a06b"],
  [/lassi|cola/i, CupSoda, "#ffc94d"],
  [/naan|bread/i, Croissant, "#f2b36b"],
  [/jamun/i, IceCreamCone, "#ff8fa8"],
  [/tikka/i, Flame, "#ff9a3d"],
  [/dosa|idli/i, CookingPot, "#7fd8ff"],
];
const dishLook = (name: string) => DISHES.find(([word]) => word.test(name)) ?? [null, Soup, "#7de8b8"] as const;

interface Address {
  text: string;
  spot: { lat: number; lng: number } | null;
}

function Stepper(props: { name: string; count: number; onChange: (count: number) => void }) {
  const { name, count, onChange } = props;
  if (count === 0)
    return (
      <Button onClick={() => onChange(1)} aria-label={`Add ${name}`}>
        Add
      </Button>
    );
  const button = "grid size-9 place-items-center rounded-lg text-black hover:bg-black/10";
  return (
    <div className="sunrise flex items-center rounded-xl text-black" role="group" aria-label={name}>
      <button type="button" className={button} aria-label="One less" onClick={() => onChange(count - 1)}>
        <Minus size={15} />
      </button>
      <span className="num w-5 text-center font-semibold" aria-live="polite">
        {count}
      </span>
      <button
        type="button"
        className={button}
        aria-label="One more"
        disabled={count >= 50}
        onClick={() => onChange(count + 1)}
      >
        <Plus size={15} />
      </button>
    </div>
  );
}

function AddressPicker(props: {
  kitchen: Restaurant;
  demo: boolean;
  address: Address;
  onChange: (address: Address) => void;
}) {
  const { kitchen, address, onChange } = props;
  const [problem, setProblem] = useState("");
  const [finding, setFinding] = useState(false);
  const home: Point | null = address.spot && [address.spot.lat, address.spot.lng];
  const from: Point = [kitchen.lat, kitchen.lng];

  const locate = () => {
    if (!navigator.geolocation) return setProblem("This browser cannot share your location.");
    setFinding(true);
    setProblem("");
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        setFinding(false);
        onChange({
          text: address.text || "My location",
          spot: { lat: coords.latitude, lng: coords.longitude },
        });
      },
      () => {
        setFinding(false);
        setProblem("We could not get your location. Tap the map instead.");
      },
      { timeout: 10_000 },
    );
  };

  return (
    <div className="space-y-2">
      <label className="block space-y-1">
        <span className="font-medium text-white">Delivery address</span>
        <input
          value={address.text}
          onChange={(e) =>
            onChange({
              text: e.target.value,
              // Only the demo may guess; a real rider would go to the wrong place.
              spot:
                address.spot ??
                (props.demo ? { lat: kitchen.lat + 0.008, lng: kitchen.lng + 0.007 } : null),
            })
          }
          maxLength={200}
          autoComplete="street-address"
          placeholder="Flat, building, street"
          className="w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2.5 placeholder:text-zinc-400"
        />
      </label>
      {props.demo && !address.text && (
        <Button
          className="w-full border-dashed py-2 text-xs"
          onClick={() =>
            onChange({ text: "12 MG Road, Bengaluru", spot: { lat: kitchen.lat + 0.008, lng: kitchen.lng + 0.007 } })
          }
        >
          <Star size={13} className="text-solar" aria-hidden /> Fill in a sample address
        </Button>
      )}
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs text-zinc-400">Tap the map to set where the rider should come.</p>
        <Button className="shrink-0 px-2.5 py-1.5 text-xs" disabled={finding} onClick={locate}>
          <LocateFixed size={14} aria-hidden /> {finding ? "Locating" : "Use my location"}
        </Button>
      </div>
      <div className="h-44 overflow-hidden rounded-lg border border-white/10">
        <CityMap zoom={14}>
          <FitTo points={home ? [from, home] : [from]} focus={`${kitchen.id}${home !== null}`} />
          <PickPoint onPick={(lat, lng) => onChange({ text: address.text, spot: { lat, lng } })} />
          {home && <Route points={[from, home]} color="#ff5c4d" faint />}
          <PlaceMarker at={from} kind="kitchen" label={kitchen.name} />
          {home && <PlaceMarker at={home} kind="home" label="Deliver here" />}
        </CityMap>
      </div>
      {problem && <Notice tone="busy">{problem}</Notice>}
    </div>
  );
}

function Checkout(props: {
  kitchen: Kitchen;
  cart: Record<string, number>;
  customer: Actor;
  demo: boolean;
  onPlaced: (order: OrderType) => void;
}) {
  const { kitchen, cart, customer, demo } = props;
  const [address, setAddress] = useStored<Address>("tomato.address", { text: "", spot: null });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lines = kitchen.menu.filter((item) => cart[item.id]);
  const total = lines.reduce((sum, item) => sum + item.price * cart[item.id]!, 0);
  const km = address.spot ? distanceKm(address.spot, kitchen) : 0;
  const far = km > MAX_KM;
  const missing = !address.text.trim()
    ? "Enter your address"
    : !address.spot
      ? "Set the spot on the map"
      : null;

  // One key per basket: pressing the button again after a lost answer cannot order twice.
  const basket = JSON.stringify([kitchen.id, cart, address]);
  const attempt = useRef({ basket: "", key: "" });

  const place = async () => {
    if (!address.spot) return;
    if (attempt.current.basket !== basket)
      attempt.current = { basket, key: crypto.randomUUID() };
    setBusy(true);
    setError("");
    try {
      const order = await api<OrderType>("/api/orders", {
        token: customer.token,
        idempotencyKey: attempt.current.key,
        body: {
          restaurant_id: kitchen.id,
          items: lines.map((item) => ({ menu_item_id: item.id, quantity: cart[item.id] })),
          delivery_address: address.text.trim(),
          delivery_lat: address.spot.lat,
          delivery_lng: address.spot.lng,
        },
      });
      if (demo) await post(`/api/eval/orders/${order.id}/pay`);
      props.onPlaced(order);
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  };

  return (
    <section aria-label="Your basket" className="card space-y-4 p-4">
      <h2 className="font-display flex items-center gap-2 text-sm font-medium text-white">
        <ShoppingBag size={17} aria-hidden /> Your basket
      </h2>
      {lines.length === 0 ? (
        <p className="text-zinc-400">Add a dish to get started.</p>
      ) : (
        <>
          <ul className="space-y-1.5">
            {lines.map((item) => (
              <li key={item.id} className="flex justify-between gap-3">
                <span>
                  <span className="num text-zinc-400">{cart[item.id]} x</span> {item.name}
                </span>
                <span className="num">{money(item.price * cart[item.id]!)}</span>
              </li>
            ))}
          </ul>
          <AddressPicker kitchen={kitchen} demo={demo} address={address} onChange={setAddress} />
          <div className="flex justify-between border-t border-white/10 pt-3 text-base font-medium text-white">
            <span>Total</span>
            <span className="num">{money(total)}</span>
          </div>
          {far && (
            <Notice tone="busy">
              That is {Math.round(km)} km from {kitchen.name}. Tap a spot
              within {MAX_KM} km.
            </Notice>
          )}
          {error && <Notice tone="tomato">{error}. Your basket is still here.</Notice>}
          <Button
            primary
            className="w-full py-3 text-base"
            disabled={busy || missing !== null || far}
            onClick={place}
          >
            {busy ? "Placing your order" : missing ? missing : `Place order, ${money(total)}`}
          </Button>
          <p className="text-center text-xs text-zinc-400">
            {demo
              ? "Demo: the payment is simulated and nothing is charged."
              : "The restaurant starts once your payment is confirmed."}
          </p>
        </>
      )}
    </section>
  );
}

function MenuRow({ item, count, onChange }: { item: MenuItem; count: number; onChange: (n: number) => void }) {
  const [, Icon, glow] = dishLook(item.name);
  return (
    <li className={`card group flex items-center gap-4 p-3 transition-colors ${count > 0 ? "border-tomato/50" : "hover:border-white/25"}`}>
      <span
        className="grid size-16 shrink-0 place-items-center rounded-full text-black/75 transition-transform duration-300 group-hover:scale-105 group-hover:-rotate-6"
        style={{
          background: `radial-gradient(circle at 32% 28%, #fff, ${glow} 45%, color-mix(in srgb, ${glow} 45%, #1a0b2e))`,
          boxShadow: `0 0 26px -6px ${glow}`,
        }}
      >
        <Icon size={28} strokeWidth={1.7} aria-hidden />
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-base font-medium text-white">{item.name}</p>
        <p className="num text-zinc-300">{money(item.price)}</p>
      </div>
      {item.available ? (
        <Stepper name={item.name} count={count} onChange={onChange} />
      ) : (
        <span className="text-zinc-400">Sold out</span>
      )}
    </li>
  );
}

/** What the dispatch engine is doing right now. */
function Pulse({ overview }: { overview: Overview }) {
  const { online_riders, stats } = overview;
  return (
    <dl className="mt-6 flex flex-wrap gap-x-8 gap-y-3 max-md:justify-center">
      {[
        [online_riders, "riders online"],
        [stats.delivered_24h, "delivered in 24 h"],
        [stats.double_assignments_24h, "double assignments"],
      ].map(([value, label]) => (
        <div key={label} className="flex flex-col-reverse">
          <dt className="text-xs text-zinc-400">{label}</dt>
          <dd className="num text-2xl font-semibold text-white">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Order(props: {
  customer: Actor;
  demo: boolean;
  restaurants: Restaurant[] | null;
  overview: Overview | null;
  onPlaced: (order: OrderType) => void;
}) {
  const [kitchen, setKitchen] = useState<Kitchen | null>(null);
  const [cart, setCart] = useState<Record<string, number>>({});
  const [error, setError] = useState("");
  const [opening, setOpening] = useState(false);
  const top = useRef<HTMLDivElement>(null);
  const basket = useRef<HTMLDivElement>(null);

  const open = async (id: string) => {
    setError("");
    setOpening(true);
    try {
      setKitchen(await api<Kitchen>(`/api/restaurants/${id}`));
      setCart({});
    } catch (e) {
      setError(message(e));
    }
    setOpening(false);
  };
  useEffect(() => {
    void top.current?.scrollTo(0, 0);
  }, [kitchen]);

  // The shortcut to the basket is only useful while the basket is off screen.
  const [basketSeen, setBasketSeen] = useState(false);
  useEffect(() => {
    if (!basket.current) return;
    const observer = new IntersectionObserver(([entry]) => setBasketSeen(entry!.isIntersecting));
    observer.observe(basket.current);
    return () => observer.disconnect();
  }, [kitchen]);

  const grid = "grid gap-3 sm:grid-cols-2 lg:grid-cols-3";
  if (!props.restaurants) return <Skeleton label="Loading restaurants" blocks={6} className={grid} />;
  if (opening) return <Skeleton label="Loading the menu" blocks={5} className="mx-auto max-w-5xl space-y-2" />;
  const count = Object.values(cart).reduce((a, b) => a + b, 0);

  return (
    <div ref={top} className="h-full overflow-y-auto">
      <div className="mx-auto max-w-5xl p-4 pb-24 md:p-8">
        {!kitchen ? (
          <>
            <section className="mb-8 flex animate-arrive flex-col-reverse items-center gap-6 md:flex-row md:gap-10">
              <div className="flex-1 max-md:text-center">
                <h2 className="font-display text-3xl leading-tight font-semibold text-balance text-white md:text-[2.7rem]">
                  Hungry? Dinner is <span className="sunrise-text">in orbit.</span>
                </h2>
                <p className="mt-4 max-w-md text-base text-zinc-300 max-md:mx-auto">
                  Pick a kitchen, place an order and watch your rider cross the city, second by second.
                </p>
                {props.overview && <Pulse overview={props.overview} />}
              </div>
              <TomatoPlanet className="w-64 shrink-0 md:w-80 lg:mr-6" />
            </section>
            <h3 className="font-display mb-3 text-base font-medium text-white">Choose a kitchen</h3>
            {error && <div className="mb-3"><Notice tone="tomato">{error}</Notice></div>}
            <ul className={grid}>
              {props.restaurants.map((r, n) => (
                <li key={r.id} className="animate-arrive" style={{ animationDelay: `${120 + n * 60}ms` }}>
                  <button
                    type="button"
                    disabled={r.is_open === false}
                    onClick={() => open(r.id)}
                    className="card group flex h-full w-full items-center gap-4 p-4 text-left transition duration-300 enabled:hover:-translate-y-1 enabled:hover:border-solar/60 disabled:opacity-50"
                  >
                    <World index={n} className="size-20 shrink-0 transition-transform duration-500 group-hover:rotate-12 group-hover:scale-110" />
                    <span>
                      <span className="block text-base font-medium text-white">{r.name}</span>
                      {r.is_open === false ? (
                        <span className="text-zinc-400">Closed</span>
                      ) : (
                        <span className="text-live">Open now</span>
                      )}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {props.restaurants.length === 0 && (
              <Empty title="No restaurants yet">An admin can add the first one.</Empty>
            )}
          </>
        ) : (
          <>
            <Button className="mb-4" onClick={() => setKitchen(null)}>
              <ArrowLeft size={16} aria-hidden /> All restaurants
            </Button>
            <div className="mb-6 flex animate-arrive items-center gap-4">
              <World index={props.restaurants.findIndex((r) => r.id === kitchen.id)} className="size-20 shrink-0" />
              <div>
                <h2 className="font-display text-xl font-semibold text-white md:text-3xl">{kitchen.name}</h2>
                <p className="mt-1 text-zinc-400">{kitchen.menu.length} dishes, cooked when you order</p>
              </div>
            </div>
            <div className="grid items-start gap-6 lg:grid-cols-[1fr_22rem]">
              <ul className="space-y-2">
                {kitchen.menu.map((item) => (
                  <MenuRow
                    key={item.id}
                    item={item}
                    count={cart[item.id] ?? 0}
                    onChange={(n) => setCart((c) => ({ ...c, [item.id]: n }))}
                  />
                ))}
              </ul>
              <div ref={basket} className="lg:sticky lg:top-4">
                <Checkout
                  kitchen={kitchen}
                  cart={cart}
                  customer={props.customer}
                  demo={props.demo}
                  onPlaced={props.onPlaced}
                />
              </div>
            </div>
            {count > 0 && !basketSeen && (
              <Button
                primary
                className="fixed inset-x-4 bottom-20 z-20 py-3 text-base shadow-lg md:hidden"
                onClick={() => basket.current?.scrollIntoView({ behavior: "smooth" })}
              >
                <ShoppingBag size={16} aria-hidden /> View basket ({count})
              </Button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
