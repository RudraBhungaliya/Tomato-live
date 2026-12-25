export type OrderStatus =
  | "PLACED"
  | "ACCEPTED"
  | "PREPARING"
  | "READY"
  | "PICKED_UP"
  | "DELIVERED"
  | "CANCELLED";

export interface Restaurant {
  id: string;
  name: string;
  is_open?: boolean; // missing on map pins
  lat: number;
  lng: number;
}

export interface MenuItem {
  id: string;
  name: string;
  price: number;
  available: boolean;
}

export type Kitchen = Restaurant & { menu: MenuItem[] };

export interface Actor {
  id: string;
  name: string;
  role: string;
  token: string;
}

export interface Actors {
  customer: Actor;
  restaurant: Actor;
  admin: Actor;
  riders: Actor[];
  restaurants: Kitchen[];
}

export interface Order {
  id: string;
  status: OrderStatus;
  total: number;
  currency: string;
  payment_status: string;
  restaurant_id: string;
  rider_id: string | null;
  items: { name: string; quantity: number }[];
  delivery_address: string;
  delivery_lat: number | null;
  delivery_lng: number | null;
  is_batched: boolean;
  surge_multiplier: number;
  created_at: string;
}

export interface OrderEvent {
  id: number;
  type: string;
  status: OrderStatus;
  actor: string;
  data: Record<string, unknown>;
  created_at: string;
}

export interface RiderPin {
  id: string;
  name: string;
  status: "FREE" | "ON_DELIVERY" | "OFFLINE";
  is_batched: boolean;
  active_orders: number;
  capacity: number;
  lat: number | null;
  lng: number | null;
}

export interface RiderInfo {
  id: string;
  online: boolean;
  active_orders: number;
  capacity: number;
}

export type OrderPin = Omit<Order, "items" | "currency" | "surge_multiplier">;

export interface OpenOffer {
  id: string;
  order_id: string;
  rider_id: string;
  round: number;
  expires_at: string;
}

export interface Overview {
  generated_at: string;
  surge_multiplier: number;
  online_riders: number;
  active_orders: number;
  orders_by_status: Partial<Record<OrderStatus, number>>;
  stats: {
    delivered_24h: number;
    losing_offers_24h: number;
    double_assignments_24h: number;
    dispatch_p95_ms: number | null;
  };
  system: {
    dlq_depth: number;
    stream_backlog: number;
    outbox_backlog: number;
    rate_limiter: string;
  };
  riders: RiderPin[];
  orders: OrderPin[];
  restaurants: Restaurant[];
  offers: OpenOffer[];
  events: (OrderEvent & { order_id: string })[];
}

export interface Offer {
  offer_id: string;
  order_id: string;
  rider_id: string;
  distance_m: number;
  created_at: string;
  expires_at: string;
  is_batched: boolean;
  restaurant: Restaurant;
  order_total: number;
  delivery_address: string;
}

export interface Location {
  rider_id: string;
  lat: number;
  lng: number;
  distance_km: number | null;
  eta_seconds: number | null;
  speed_kmh: number | null;
}

export interface SupportAnswer {
  answer: string;
  delay_reason: string;
  tools_used: string[];
  facts_snapshot: Record<string, unknown>;
  source: "llm" | "rules";
}

export interface RaceResult {
  order_id: string;
  winners: number;
  blocked: number;
  accepted_rows_in_database: number;
  total_ms: number;
  racers: { rider: string; status: number; code: string; ms: number }[];
}
