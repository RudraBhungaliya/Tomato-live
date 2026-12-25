import L from "leaflet";
import { type ReactNode, useEffect } from "react";
import { MapContainer, Marker, Polyline, TileLayer, Tooltip, useMap, useMapEvents } from "react-leaflet";

// Other providers bring their own style, so only the default light tiles are darkened.
const OSM = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const TILES: string = import.meta.env.VITE_TILE_URL || OSM;

export type Point = [number, number];
export const CITY: Point = [12.9716, 77.5996];

const svg = (path: string) =>
  `<i><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">${path}</svg></i>`;

const pin = (className: string, size: number, html = "<i></i>") =>
  L.divIcon({ className, html, iconSize: [size, size], iconAnchor: [size / 2, size / 2] });

const KITCHEN = pin(
  "pin-kitchen",
  22,
  svg('<path d="M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2M7 2v20M21 15V2a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2h3Zm0 0v7"/>'),
);
const HOME = pin("pin-home", 20, svg('<path d="M3 11 12 3l9 8M5 10v10h14V10"/>'));

const COLORS = { FREE: "#10b981", ON_DELIVERY: "#f59e0b", OFFLINE: "#71717a" };
const riderIcons = new Map<string, L.DivIcon>();

/** Icons are shared: a new one would replace the element and cancel its movement. */
function riderIcon(status: keyof typeof COLORS, batched: boolean, large: boolean) {
  const key = `${status}${batched}${large}`;
  let icon = riderIcons.get(key);
  if (!icon) {
    const name = `pin-rider${batched ? " is-batched" : ""}`;
    icon = pin(name, large ? 20 : 13, `<i style="--pin:${COLORS[status]}"></i>`);
    riderIcons.set(key, icon);
  }
  return icon;
}

export function RiderMarker(props: {
  at: Point;
  status: keyof typeof COLORS;
  batched?: boolean;
  large?: boolean;
  children?: ReactNode;
}) {
  return (
    <Marker
      position={props.at}
      icon={riderIcon(props.status, props.batched ?? false, props.large ?? false)}
      keyboard={false}
      zIndexOffset={500}
    >
      {props.children && <Tooltip direction="top">{props.children}</Tooltip>}
    </Marker>
  );
}

export function PlaceMarker({ at, kind, label }: { at: Point; kind: "kitchen" | "home"; label: string }) {
  return (
    <Marker position={at} icon={kind === "kitchen" ? KITCHEN : HOME} keyboard={false}>
      <Tooltip direction="top">{label}</Tooltip>
    </Marker>
  );
}

export function Route({ points, color, faint }: { points: Point[]; color: string; faint?: boolean }) {
  return (
    <Polyline
      positions={points}
      className="route"
      pathOptions={{ color, weight: faint ? 1.5 : 2.5, opacity: faint ? 0.45 : 0.85 }}
    />
  );
}

/** Frame the given points whenever `focus` changes, not on every move. */
export function FitTo({ points, focus }: { points: Point[]; focus: string }) {
  const map = useMap();
  const ready = points.length > 0;
  useEffect(() => {
    if (ready) map.fitBounds(L.latLngBounds(points), { padding: [60, 60], maxZoom: 15 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, focus, ready]);
  return null;
}

/** Reports where the user clicks. */
export function PickPoint({ onPick }: { onPick: (lat: number, lng: number) => void }) {
  useMapEvents({ click: (e) => onPick(e.latlng.lat, e.latlng.lng) });
  return null;
}

function KeepSized() {
  const map = useMap();
  useEffect(() => {
    const observer = new ResizeObserver(() => map.invalidateSize());
    observer.observe(map.getContainer());
    return () => {
      observer.disconnect();
      // Leaflet finishes a zoom on a timer, which fails if the map is gone by then.
      Object.assign(map, { _animatingZoom: false });
    };
  }, [map]);
  return null;
}

export function CityMap({ children, zoom = 13 }: { children: ReactNode; zoom?: number }) {
  return (
    <MapContainer center={CITY} zoom={zoom} zoomControl={false} className="isolate">
      <TileLayer
        url={TILES}
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        className={TILES === OSM ? "dark-tiles" : undefined}
        maxZoom={19}
      />
      <KeepSized />
      {children}
    </MapContainer>
  );
}
