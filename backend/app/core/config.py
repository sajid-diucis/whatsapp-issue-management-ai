"""Application settings loaded from environment variables and an optional root `.env` file."""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]

DEV_DATABASE_URL = "postgresql+asyncpg://app:app@localhost:5432/app"


class Settings(BaseSettings):
    """Environment-based configuration.

    Precedence: environment variables, then the root `.env` file, then defaults.
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "WhatsApp Issue Management AI"
    app_env: str = "development"
    debug: bool = False
    log_level: str = "INFO"
    database_url: str = DEV_DATABASE_URL

    # Webhook / Meta Cloud API
    webhook_verify_token: str = ""
    meta_app_secret: str = ""
    # Webhook / WAHA (unofficial WhatsApp HTTP API gateway)
    waha_webhook_secret: str = ""
    max_webhook_bytes: int = 1_048_576

    # AI provider (Groq)
    groq_api_key: str = ""
    groq_model: str = "qwen/qwen3.8-27b"
    groq_timeout_seconds: float = 60.0
    groq_max_tokens: int = 1024
    groq_retries: int = 2
    extraction_schema_version: int = 1

    # Background jobs
    job_max_attempts: int = 5
    job_backoff_base_seconds: float = 2.0
    job_backoff_max_seconds: float = 300.0

    # WAHA outbound API (used to reply to reporters)
    waha_api_key: str = ""
    waha_api_url: str = "http://localhost:3000"
    waha_session: str = "default"
    waha_api_timeout_seconds: float = 30.0

    # Outbound notifications (disabled until explicitly enabled)
    whatsapp_ack_enabled: bool = False
    whatsapp_resolution_notify_enabled: bool = False
    ack_confidence_threshold: float = 0.6

    # Semantic duplicate detection (M2.2)
    dedup_enabled: bool = True
    dedup_prefilter_min_score: float = 0.1
    dedup_exact_title_min_score: float = 0.8
    dedup_max_candidates: int = 5
    dedup_min_confidence: float = 0.8

    # Admin API (minimal shared-key auth for authorized actions; real auth later)
    admin_api_key: str = ""

    # SLA / follow-up engine (M4). Deterministic rule-based timing; these are
    # overridable per-urgency in the DB (sla_policies) by super admins. The
    # worker reads policies from the DB, never these defaults directly.
    sla_enabled: bool = True
    sla_eval_interval_seconds: int = 60
    # Periodic sweep that resolves temporary @lid reporter ids to real @c.us
    # phone numbers through the WAHA contacts API (best-effort, idempotent).
    reporter_lid_resolve_interval_seconds: int = 60
    sla_due_soon_minutes: int = 60  # how early before a deadline DUE_SOON appears
    sla_waiting_reminder_interval_minutes: int = 1440
    sla_pause_escalation_on_waiting: bool = True
    sla_continue_resolution_on_waiting: bool = True
    sla_notifications_enabled: bool = True       # dashboard notification center
    sla_whatsapp_notifications_enabled: bool = False
    sla_max_escalation_level: int = 3
    sla_escalation_recipient_email: str = ""     # level-3 recipient (optional)
    sla_default_policies: dict = {
        "critical": {"response_minutes": 15, "resolution_minutes": 240, "first_reminder_minutes": 15, "first_escalation_minutes": 30, "repeat_escalation_minutes": 30},
        "high": {"response_minutes": 60, "resolution_minutes": 480, "first_reminder_minutes": 60, "first_escalation_minutes": 120, "repeat_escalation_minutes": 120},
        "medium": {"response_minutes": 360, "resolution_minutes": 2880, "first_reminder_minutes": 360, "first_escalation_minutes": 720, "repeat_escalation_minutes": 720},
        "low": {"response_minutes": 1440, "resolution_minutes": 10080, "first_reminder_minutes": 1440, "first_escalation_minutes": 2880, "repeat_escalation_minutes": 1440},
        "unknown": {"response_minutes": 360, "resolution_minutes": 2880, "first_reminder_minutes": 360, "first_escalation_minutes": 720, "repeat_escalation_minutes": 720},
    }

    # M5: reporter communication / evidence (all outbound disabled until enabled)
    whatsapp_admin_dm_enabled: bool = False
    whatsapp_auto_followup_enabled: bool = False
    reporter_followup_max_per_issue: int = 3
    reporter_followup_cooldown_minutes: int = 720
    conversation_expiry_hours: int = 72
    media_storage_dir: str = "data/media"
    media_max_size_bytes: int = 15_000_000
    # M5 evidence backfill: media messages received within this many minutes
    # BEFORE a genuine problem report are attached to that report's issue as
    # evidence (0 disables backfill). Time-window based, not caption based.
    evidence_window_minutes: int = 10

    # Guest (read-only viewer) login for demos. Disabled by default; when
    # enabled, POST /admin/auth/guest-login issues a viewer session for the
    # guest account below without a password. Never enable on a public
    # production deployment.
    guest_login_enabled: bool = False
    guest_login_email: str = "guest@example.com"
    # Admin dashboard auth (httpOnly cookie sessions + CORS for direct calls)
    admin_session_cookie: str = "admin_session"
    admin_session_max_hours: int = 12
    # Comma-separated origins allowed to call the admin API directly with
    # credentials (the Next.js dashboard normally proxies /api, same-origin).
    admin_cors_origins: str = "http://localhost:3001,http://127.0.0.1:3001"

    @property
    def admin_cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.admin_cors_origins.split(",") if o.strip()]

    @field_validator("app_env")
    @classmethod
    def validate_app_env(cls, value: str) -> str:
        allowed = {"development", "test", "production"}
        if value not in allowed:
            raise ValueError(f"APP_ENV must be one of: {', '.join(sorted(allowed))}")
        return value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str, info):
        if info.data.get("app_env") == "production" and value == DEV_DATABASE_URL:
            raise ValueError("DATABASE_URL must be set explicitly in production")
        return value

    @field_validator("job_max_attempts")
    @classmethod
    def validate_job_max_attempts(cls, value: int) -> int:
        if value < 1:
            raise ValueError("JOB_MAX_ATTEMPTS must be >= 1")
        return value

    @field_validator("job_backoff_base_seconds")
    @classmethod
    def validate_backoff_base(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("JOB_BACKOFF_BASE_SECONDS must be > 0")
        return value

    @field_validator("groq_timeout_seconds")
    @classmethod
    def validate_groq_timeout(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("GROQ_TIMEOUT_SECONDS must be > 0")
        return value

    @field_validator("ack_confidence_threshold")
    @classmethod
    def validate_ack_confidence_threshold(cls, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise ValueError("ACK_CONFIDENCE_THRESHOLD must be between 0 and 1")
        return value

    @field_validator(
        "dedup_prefilter_min_score",
        "dedup_exact_title_min_score",
        "dedup_min_confidence",
    )
    @classmethod
    def validate_dedup_scores(cls, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise ValueError("dedup score thresholds must be between 0 and 1")
        return value

    @field_validator("dedup_max_candidates")
    @classmethod
    def validate_dedup_max_candidates(cls, value: int) -> int:
        if value < 1:
            raise ValueError("DEDUP_MAX_CANDIDATES must be >= 1")
        return value

    @field_validator("reporter_followup_max_per_issue")
    @classmethod
    def validate_followup_max(cls, value: int) -> int:
        if value < 0:
            raise ValueError("REPORTER_FOLLOWUP_MAX_PER_ISSUE must be >= 0")
        return value

    @field_validator("reporter_followup_cooldown_minutes")
    @classmethod
    def validate_followup_cooldown(cls, value: int) -> int:
        if value < 0:
            raise ValueError("REPORTER_FOLLOWUP_COOLDOWN_MINUTES must be >= 0")
        return value

    @field_validator("conversation_expiry_hours")
    @classmethod
    def validate_conversation_expiry(cls, value: int) -> int:
        if value < 1:
            raise ValueError("CONVERSATION_EXPIRY_HOURS must be >= 1")
        return value

    @field_validator("waha_api_timeout_seconds")
    @classmethod
    def validate_waha_timeout(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("WAHA_API_TIMEOUT_SECONDS must be > 0")
        return value

    @model_validator(mode="after")
    def validate_production_webhook_secrets(self):
        if self.app_env == "production":
            if not self.webhook_verify_token:
                raise ValueError("WEBHOOK_VERIFY_TOKEN must be set in production")
            if not self.meta_app_secret:
                raise ValueError("META_APP_SECRET must be set in production")
            if not self.waha_webhook_secret:
                raise ValueError("WAHA_WEBHOOK_SECRET must be set in production")
            if not self.groq_api_key:
                raise ValueError("GROQ_API_KEY must be set in production")
            if (self.whatsapp_ack_enabled or self.whatsapp_resolution_notify_enabled) and not self.waha_api_key:
                raise ValueError("WAHA_API_KEY must be set in production when outbound notifications are enabled")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
