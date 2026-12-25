import type { OrderEvent, OrderStatus } from "./types";

export const shortId = (id: string) => id.slice(0, 6);

export const money = (minor: number) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(minor / 100);

export const clock = (iso: string) =>
  new Date(iso).toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });

export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export const secondsUntil = (iso: string, now: number) => (Date.parse(iso) - now) / 1000;

type Tone = "live" | "busy" | "tomato" | "batch" | "quiet";

const EVENTS: Record<string, [label: string, tone: Tone]> = {
  ORDER_PLACED: ["Order placed", "quiet"],
  PAYMENT_SUCCEEDED: ["Payment succeeded", "live"],
  PAYMENT_FAILED: ["Payment failed", "tomato"],
  PAYMENT_AMOUNT_MISMATCH: ["Payment amount wrong", "tomato"],
  PAYMENT_AFTER_CANCEL: ["Paid after cancelling", "tomato"],
  ORDER_ACCEPTED: ["Kitchen accepted", "quiet"],
  ORDER_PREPARING: ["Preparing", "quiet"],
  ORDER_READY: ["Ready for pickup", "busy"],
  OFFER_SENT: ["Offer sent", "quiet"],
  OFFER_EXPIRED: ["Offer expired", "tomato"],
  OFFER_DECLINED: ["Offer declined", "tomato"],
  DISPATCH_NO_RIDERS: ["No rider in range", "tomato"],
  OFFER_ACCEPTED: ["Offer accepted", "live"],
  BATCH_ASSIGNED: ["Batched onto a trip", "batch"],
  ORDER_PICKED_UP: ["Picked up", "busy"],
  ORDER_DELIVERED: ["Delivered", "live"],
  ORDER_CANCELLED: ["Cancelled", "tomato"],
};

export function describeEvent(event: Pick<OrderEvent, "type" | "data">) {
  const [label, tone] = EVENTS[event.type] ?? [event.type, "quiet" as Tone];
  const { data } = event;
  let detail = "";
  if (event.type === "OFFER_SENT") {
    const names = (data.rider_names as string[] | undefined) ?? [];
    const shown = names.slice(0, 3).map(riderName).join(", ");
    detail = `Round ${data.round}: ${shown}${names.length > 3 ? ` +${names.length - 3}` : ""}`;
  } else if (typeof data.rider_name === "string") {
    detail = riderName(data.rider_name);
  } else if (typeof data.reason === "string") {
    detail = data.reason;
  }
  return { label, tone, detail };
}

/** "Eval Rider 007" -> "Rider 007" */
export const riderName = (name: string) => name.replace(/^Eval /, "");

export const STEPS: { status: OrderStatus; label: string; event: string }[] = [
  { status: "PLACED", label: "Placed", event: "ORDER_PLACED" },
  { status: "ACCEPTED", label: "Accepted", event: "ORDER_ACCEPTED" },
  { status: "READY", label: "Ready", event: "ORDER_READY" },
  { status: "PICKED_UP", label: "Picked up", event: "ORDER_PICKED_UP" },
  { status: "DELIVERED", label: "Delivered", event: "ORDER_DELIVERED" },
];

const STATUS_LABELS: Record<OrderStatus, string> = {
  PLACED: "Placed",
  ACCEPTED: "Cooking",
  PREPARING: "Cooking",
  READY: "Ready",
  PICKED_UP: "On the way",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};
export const statusLabel = (status: OrderStatus) => STATUS_LABELS[status];

export const isOver = (status: OrderStatus) => status === "DELIVERED" || status === "CANCELLED";

/** What is happening, in the words a customer would use. */
export function headline(order: {
  status: OrderStatus;
  payment_status: string;
  rider_id: string | null;
}): string {
  switch (order.status) {
    case "PLACED":
      return order.payment_status === "PAID"
        ? "Waiting for the restaurant to accept"
        : "Waiting for your payment";
    case "ACCEPTED":
    case "PREPARING":
      return "Your food is being cooked";
    case "READY":
      return order.rider_id ? "Your rider is collecting the food" : "Food is ready, finding a rider";
    case "PICKED_UP":
      return "Your food is on the way";
    case "DELIVERED":
      return "Delivered. Enjoy your meal!";
    case "CANCELLED":
      return "This order was cancelled";
  }
}

type LatLng = { lat: number; lng: number };

export function distanceKm(a: LatLng, b: LatLng): number {
  const rad = Math.PI / 180;
  const h =
    Math.sin(((b.lat - a.lat) * rad) / 2) ** 2 +
    Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(((b.lng - a.lng) * rad) / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(h));
}

/** The point `share` of the way from `a` to `b`. */
export const between = (a: LatLng, b: LatLng, share: number): LatLng => {
  const s = Math.max(0, Math.min(1, share));
  return { lat: a.lat + (b.lat - a.lat) * s, lng: a.lng + (b.lng - a.lng) * s };
};

/** Index of the current step. PREPARING is part of ACCEPTED; a cancelled order keeps its last. */
export function stepIndex(status: OrderStatus, events: Pick<OrderEvent, "type">[]): number {
  if (status === "PREPARING") return 1;
  if (status === "CANCELLED") {
    const reached = new Set(events.map((e) => e.type));
    return STEPS.findLastIndex((s) => reached.has(s.event));
  }
  return STEPS.findIndex((s) => s.status === status);
}
