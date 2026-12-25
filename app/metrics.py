from prometheus_client import Counter, Gauge, Histogram

HTTP_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP latency by route template (SSE streams excluded)",
    ["method", "route", "status"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
SSE_ACTIVE = Gauge("sse_active_connections", "Open SSE streams", ["kind"])
RATE_LIMITED = Counter("rate_limited_total", "Requests rejected with 429", ["bucket"])

DISPATCH_LATENCY = Histogram(
    "dispatch_latency_seconds",
    "Order READY to first offer created",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120),
)
ASSIGN_LATENCY = Histogram(
    "assignment_latency_seconds",
    "Order READY to rider assigned",
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300),
)
OFFERS = Counter("dispatch_offers_total", "Offers by outcome", ["outcome"])
DISPATCH_RESULTS = Counter("dispatch_results_total", "Dispatch job outcomes", ["result"])
DOUBLE_ASSIGNMENTS = Gauge(
    "double_assignments", "Orders assigned to two riders in the last 24 h; must stay 0"
)
REDISPATCHED = Counter("dispatch_watchdog_total", "READY orders rescued by the watchdog")

OUTBOX_PUBLISHED = Counter("outbox_published_total", "Outbox rows relayed to Redis")
OUTBOX_FAILURES = Counter("outbox_publish_failures_total", "Failed relay batches")
OUTBOX_BACKLOG = Gauge("outbox_backlog", "Due outbox rows not yet published")
OUTBOX_OLDEST = Gauge("outbox_oldest_due_seconds", "Age of the oldest due outbox row")

STREAM_LAG = Gauge("redis_stream_lag", "Entries not yet delivered to the group", ["stream"])
STREAM_PENDING = Gauge("redis_stream_pending", "Delivered but unacknowledged", ["stream"])
DLQ_SIZE = Gauge("dispatch_dlq_size", "Messages in the dead letter queue")
LOCATIONS_FLUSHED = Counter("rider_locations_flushed_total", "Breadcrumbs written to Postgres")
WORKER_ERRORS = Counter("worker_loop_errors_total", "Unhandled errors by loop", ["loop"])
