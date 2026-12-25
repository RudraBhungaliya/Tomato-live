"""Runtime configuration. Everything comes from the environment; see .env.example."""

from functools import lru_cache
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-only-jwt-secret-change-me-0123456789"
TEST_WEBHOOK_SECRET = "whsec_aiopen_r2_test"
LOCAL_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "test", "grading", "production"] = "development"
    log_level: str = "INFO"

    # Hosting providers hand out plain postgres:// URLs with libpq options; those work too.
    database_url: str = "postgresql+asyncpg://tomato:tomato@localhost:5432/tomato"
    db_pool_size: int = 20
    db_max_overflow: int = 10
    # Set when connecting through PgBouncer in transaction-pooling mode.
    db_pgbouncer: bool = False
    redis_url: str = "redis://localhost:6379/0"
    redis_max_connections: int = 200  # per client; callers wait for a free one

    # Run the background workers inside the API process: one small container does everything.
    # Only with a single API process; otherwise run them separately.
    workers_in_api: bool = False

    jwt_secret: str = DEV_JWT_SECRET
    jwt_ttl_seconds: int = 12 * 3600

    webhook_secret: str = TEST_WEBHOOK_SECRET
    webhook_signature_header: str = "X-Signature"
    webhook_tolerance_seconds: int = 300

    eval_enabled: bool = False
    docs_enabled: bool = True
    # Comma-separated. The local dashboard is always allowed outside production.
    cors_origins: str = ""
    max_body_bytes: int = 64 * 1024

    rate_limit_per_minute: int = 600
    rate_limit_auth_per_minute: int = 30
    rate_limit_support_per_minute: int = 20
    rate_limit_webhook_per_minute: int = 6000

    # Dispatch
    offer_ttl_seconds: int = 30
    dispatch_fanout: int = 3  # riders offered the order at once, per round
    dispatch_watchdog_seconds: int = 60
    dispatch_max_retries: int = 5
    dispatch_retry_base_seconds: float = 0.5
    dispatch_claim_idle_ms: int = 10_000
    dispatch_concurrency: int = 10
    location_ttl_seconds: int = 60

    outbox_poll_seconds: float = 0.1
    outbox_batch_size: int = 100
    outbox_lease_seconds: int = 30
    outbox_retention_days: int = 7
    reaper_interval_seconds: float = 1.0
    location_flush_seconds: float = 15.0

    sse_heartbeat_seconds: float = 15.0
    worker_metrics_port: int = 9100

    # Off by default: enabling it sends order facts to the Claude API and costs money.
    support_llm_enabled: bool = False
    support_llm_model: str = "claude-opus-5-6"
    support_llm_timeout_seconds: float = 20.0

    otel_exporter_otlp_endpoint: str | None = None

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]
        local = [] if self.app_env == "production" else LOCAL_ORIGINS
        return ["*"] if "*" in origins else [*dict.fromkeys([*local, *origins])]

    @field_validator("database_url")
    @classmethod
    def _use_asyncpg(cls, url: str) -> str:
        scheme, _, rest = url.partition("://")
        if scheme in ("postgres", "postgresql"):
            url = f"postgresql+asyncpg://{rest}"
        return url.replace("sslmode=", "ssl=")

    @model_validator(mode="after")
    def _refuse_unsafe_deployments(self) -> "Settings":
        if self.app_env in ("grading", "production") and (
            self.jwt_secret == DEV_JWT_SECRET or len(self.jwt_secret) < 32
        ):
            raise ValueError("JWT_SECRET must be a unique value of at least 32 characters")
        if self.app_env == "production":
            if self.webhook_secret == TEST_WEBHOOK_SECRET:
                raise ValueError("WEBHOOK_SECRET is still the public test secret")
            if self.eval_enabled:
                raise ValueError("EVAL_ENABLED hands out admin tokens; not allowed in production")
            if "*" in self.cors_origin_list:
                raise ValueError("CORS_ORIGINS must be an explicit allowlist in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
