"""OpenTelemetry tracing. A no-op unless OTEL_EXPORTER_OTLP_ENDPOINT is set."""

from opentelemetry import propagate, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.config import get_settings
from app.logs import current_request_id

tracer = trace.get_tracer("tomato-live")


def setup_tracing(service: str) -> None:
    endpoint = get_settings().otel_exporter_otlp_endpoint
    if not endpoint:
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    provider = TracerProvider(resource=Resource.create({"service.name": f"tomato-{service}"}))
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces"))
    )
    trace.set_tracer_provider(provider)


def outgoing_headers() -> dict[str, str]:
    """Correlation headers stored on outbox rows and carried into Redis Streams."""
    headers: dict[str, str] = {}
    propagate.inject(headers)
    if request_id := current_request_id():
        headers["request_id"] = request_id
    return headers


extract = propagate.extract
