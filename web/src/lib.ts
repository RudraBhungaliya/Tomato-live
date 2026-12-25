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

/** Index of the current step. PREPARING is part of ACCEPTED; a cancelled order keeps its last. */
export function stepIndex(status: OrderStatus, events: Pick<OrderEvent, "type">[]): number {
  if (status === "PREPARING") return 1;
  if (status === "CANCELLED") {
    const reached = new Set(events.map((e) => e.type));
    return STEPS.findLastIndex((s) => reached.has(s.event));
  }
  return STEPS.findIndex((s) => s.status === status);
}
