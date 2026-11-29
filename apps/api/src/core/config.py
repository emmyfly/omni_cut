import os
import re
import json
import logging
from decimal import Decimal
from typing import List, Optional, Any, Union
from urllib.parse import urlsplit
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def load_runtime_secret(env_var: str, file_env_var: Optional[str] = None, default_path: Optional[str] = None) -> Optional[str]:
    """
    Loads runtime secrets safely supporting:
    1. Direct environment variable (e.g. RUNWAY_API_KEY).
    2. File-based secret injection (e.g. RUNWAY_API_KEY_FILE).
    3. Standard container secret mount paths (e.g. /run/secrets/runway_api_key).
    Returns None if missing, blank, or inaccessible.
    """
    direct = os.getenv(env_var)
    if direct and direct.strip():
        return direct.strip()
    if file_env_var:
        fpath = os.getenv(file_env_var)
        if fpath and os.path.isfile(fpath):
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                    if content:
                        return content
            except Exception as ex:
                # Never log the content or path: only that a configured secret could not be read.
                logging.getLogger(__name__).warning(f"Secret file for {env_var} exists but could not be read ({type(ex).__name__})")
    if default_path and os.path.isfile(default_path):
        try:
            with open(default_path, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if content:
                    return content
        except Exception as ex:
            logging.getLogger(__name__).warning(f"Secret file for {env_var} exists but could not be read ({type(ex).__name__})")
    return None


class Settings(BaseSettings):
    """
    Unified Application Configuration for OmniCut AI Video Editing Platform.
    Supports Environment Separation: development, test, staging, production.
    """
    # --------------------------------------------------------------------------
    # 1. Application & Environment
    # --------------------------------------------------------------------------
    PROJECT_NAME: str = "OmniCut AI Video Editor"
    API_V1_STR: str = "/api/v1"
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")  # "development", "test", "staging", "production"
    DEBUG: bool = os.getenv("DEBUG", "false").lower() == "true"
    DOCS_URL: Optional[str] = "/api/v1/docs"
    REDOC_URL: Optional[str] = "/api/v1/redoc"
    OPENAPI_URL: Optional[str] = "/api/v1/openapi.json"

    # --------------------------------------------------------------------------
    # 2. Authentication & Security
    # --------------------------------------------------------------------------
    REQUIRE_AUTH: bool = os.getenv("REQUIRE_AUTH", "false").lower() == "true"
    SECRET_KEY: str = os.getenv("SECRET_KEY", "dev-super-secret-key-change-in-production-1234567890")
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", str(60 * 24 * 7)))
    RATE_LIMIT_ENABLED: bool = os.getenv("RATE_LIMIT_ENABLED", "true").lower() == "true"
    # How many reverse proxies in front of the API append to X-Forwarded-For. The client address is the Nth entry
    # from the right (anything left of that was supplied by the caller). 0 ignores the header.
    TRUSTED_PROXY_HOPS: int = int(os.getenv("TRUSTED_PROXY_HOPS", "1"))

    # --------------------------------------------------------------------------
    # 3. Database (PostgreSQL & SQLite Fallback)
    # --------------------------------------------------------------------------
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL", 
        "postgresql+asyncpg://postgres:postgres@localhost:5432/omnicut"
    )
    SQLITE_URL: str = "sqlite+aiosqlite:///./omnicut_dev.db"
    DB_POOL_SIZE: int = int(os.getenv("DB_POOL_SIZE", "10"))
    DB_MAX_OVERFLOW: int = int(os.getenv("DB_MAX_OVERFLOW", "20"))
    DB_POOL_TIMEOUT: int = int(os.getenv("DB_POOL_TIMEOUT", "30"))
    # Seconds to wait for a NEW database connection. asyncpg defaults to 60 s, which turns a paused or
    # unreachable database into minute-long hangs on every request; fail fast instead.
    DB_CONNECT_TIMEOUT: int = int(os.getenv("DB_CONNECT_TIMEOUT", "10"))
    DB_POOL_RECYCLE: int = int(os.getenv("DB_POOL_RECYCLE", "1800"))
    DB_POOL_PRE_PING: bool = os.getenv("DB_POOL_PRE_PING", "true").lower() == "true"

    # --------------------------------------------------------------------------
    # 4. Redis & Background Workers
    # --------------------------------------------------------------------------
    REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    REDIS_MAX_CONNECTIONS: int = int(os.getenv("REDIS_MAX_CONNECTIONS", "50"))
    REDIS_SOCKET_TIMEOUT: float = float(os.getenv("REDIS_SOCKET_TIMEOUT", "5.0"))
    REDIS_RETRY_ON_TIMEOUT: bool = os.getenv("REDIS_RETRY_ON_TIMEOUT", "true").lower() == "true"
    ENABLE_CELERY: bool = os.getenv("ENABLE_CELERY", "false").lower() == "true"
    # Stuck-job recovery. The reaper fails jobs that stopped responding. Jobs running inside the API process
    # (recorded as runner="inline") cannot survive a restart, so those are failed at startup. That startup step
    # assumes a single API instance: turn JOB_RECOVER_ON_STARTUP off before running more than one.
    JOB_REAPER_ENABLED: bool = os.getenv("JOB_REAPER_ENABLED", "true").lower() == "true"
    JOB_REAPER_INTERVAL_SECONDS: float = float(os.getenv("JOB_REAPER_INTERVAL_SECONDS", "60"))
    JOB_RECOVER_ON_STARTUP: bool = os.getenv("JOB_RECOVER_ON_STARTUP", "true").lower() == "true"
    CELERY_BROKER_URL: Optional[str] = os.getenv("CELERY_BROKER_URL", None)
    CELERY_RESULT_BACKEND: Optional[str] = os.getenv("CELERY_RESULT_BACKEND", None)

    # --------------------------------------------------------------------------
    # 5. Media Storage (S3-Compatible / Local Storage Fallback)
    # --------------------------------------------------------------------------
    S3_ENDPOINT_URL: Optional[str] = os.getenv("S3_ENDPOINT_URL", "http://localhost:9000")
    S3_ACCESS_KEY: str = os.getenv("S3_ACCESS_KEY", "minioadmin")
    S3_SECRET_KEY: str = os.getenv("S3_SECRET_KEY", "minioadmin")
    S3_BUCKET_NAME: str = os.getenv("S3_BUCKET_NAME", "omnicut-media")
    S3_REGION: str = os.getenv("S3_REGION", "us-east-1")
    S3_SIGNATURE_VERSION: str = os.getenv("S3_SIGNATURE_VERSION", "s3v4")
    USE_LOCAL_STORAGE_FALLBACK: bool = os.getenv("USE_LOCAL_STORAGE_FALLBACK", "true").lower() == "true"
    LOCAL_STORAGE_DIR: str = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../storage_data"))

    # --------------------------------------------------------------------------
    # 6. CORS & Origins
    # --------------------------------------------------------------------------
    CORS_ORIGINS: Union[List[str], str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "https://omni-cut.vercel.app",
        "https://omnicut.vercel.app",
        "https://omnicut-staging.vercel.app",
        "https://omnicut-staging-web.vercel.app",
    ]
    # Optional regex for extra origins such as Vercel preview deployments. Must be scoped to
    # your own team/project (e.g. r"^https://omnicut-[a-z0-9-]+-myteam\.vercel\.app$"); a bare
    # "*.vercel.app" pattern lets anyone host a page that calls this API.
    CORS_ORIGIN_REGEX: Optional[str] = os.getenv("CORS_ORIGIN_REGEX") or None
    CORS_ALLOW_CREDENTIALS: bool = True
    # The project's own frontends are always allowed. A CORS_ORIGINS environment variable
    # replaces the default list above, so without this a host-side typo or omission locks the
    # production site out of its own API.
    TRUSTED_FRONTEND_ORIGINS: List[str] = [
        "https://omni-cut.vercel.app",
        "https://omnicut.vercel.app",
    ]

    @property
    def effective_cors_origins(self) -> List[str]:
        """CORS_ORIGINS plus the trusted frontends and FRONTEND_URL, de-duplicated, order kept."""
        extra = [self.FRONTEND_URL.rstrip("/")] if self.FRONTEND_URL else []
        merged = list(self.CORS_ORIGINS) + list(self.TRUSTED_FRONTEND_ORIGINS) + extra
        return list(dict.fromkeys(o for o in merged if o))

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> List[str]:
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return [
                    "http://localhost:3000",
                    "http://127.0.0.1:3000",
                    "http://localhost:5173",
                ]
            if v.startswith("[") and v.endswith("]"):
                try:
                    res = json.loads(v)
                    if isinstance(res, list):
                        return [str(item).strip() for item in res if item]
                except Exception:
                    pass
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    # --------------------------------------------------------------------------
    # 7. Logging Configuration
    # --------------------------------------------------------------------------
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
    LOG_FORMAT: str = os.getenv("LOG_FORMAT", "standard")  # "standard" or "json"

    # --------------------------------------------------------------------------
    # 8. Timeouts, Upload & Render Limits
    # --------------------------------------------------------------------------
    REQUEST_TIMEOUT_SECONDS: int = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "60"))
    RENDER_JOB_TIMEOUT_SECONDS: int = int(os.getenv("RENDER_JOB_TIMEOUT_SECONDS", "1800"))
    AI_REQUEST_TIMEOUT_SECONDS: int = int(os.getenv("AI_REQUEST_TIMEOUT_SECONDS", "120"))
    MAX_UPLOAD_SIZE_BYTES: int = int(os.getenv("MAX_UPLOAD_SIZE_BYTES", str(2 * 1024 * 1024 * 1024)))  # 2 GB limit default
    ALLOWED_VIDEO_EXTENSIONS: List[str] = [
        ".mp4", ".mov", ".webm", ".mkv",
        # common on Android phones and messaging apps (WhatsApp saves .3gp)
        ".3gp", ".3g2", ".m4v", ".avi",
        ".jpg", ".jpeg", ".png", ".webp", ".gif"
    ]
    ALLOWED_VIDEO_MIME_TYPES: List[str] = [
        "video/mp4",
        "video/quicktime",
        "video/webm",
        "video/x-matroska",
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/gif",
        "application/octet-stream"
    ]
    MAX_RENDER_DURATION_SECONDS: int = int(os.getenv("MAX_RENDER_DURATION_SECONDS", "1800"))  # 30 min maximum timeline
    MAX_CONCURRENT_RENDERS: int = int(os.getenv("MAX_CONCURRENT_RENDERS", "2"))
    RENDER_OUTPUT_MAX_BITRATE_KBPS: int = int(os.getenv("RENDER_OUTPUT_MAX_BITRATE_KBPS", "25000"))

    # --------------------------------------------------------------------------
    # 9. AI / Multimodal LLM Providers
    # --------------------------------------------------------------------------
    AI_PROVIDER: str = os.getenv("AI_PROVIDER", "mock")  # "mock", "openai", "gemini"
    OPENAI_API_KEY: Optional[str] = os.getenv("OPENAI_API_KEY", None)
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o")
    GEMINI_API_KEY: Optional[str] = os.getenv("GEMINI_API_KEY", None)
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-1.5-pro")

    # --------------------------------------------------------------------------
    # 10. Regional African Payments (Paystack & Flutterwave)
    # --------------------------------------------------------------------------
    PAYSTACK_SECRET_KEY: Optional[str] = os.getenv("PAYSTACK_SECRET_KEY", None)
    PAYSTACK_PUBLIC_KEY: Optional[str] = os.getenv("PAYSTACK_PUBLIC_KEY", None)
    FLUTTERWAVE_SECRET_KEY: Optional[str] = os.getenv("FLUTTERWAVE_SECRET_KEY", None)
    FLUTTERWAVE_PUBLIC_KEY: Optional[str] = os.getenv("FLUTTERWAVE_PUBLIC_KEY", None)
    PAYMENT_WEBHOOK_SECRET: str = os.getenv("PAYMENT_WEBHOOK_SECRET", "dev-webhook-secret-key-123")
    FRONTEND_URL: str = os.getenv("FRONTEND_URL", "http://localhost:3000")
    # Explicit opt-in for fake gateway responses (local development and tests only).
    # Never enable in a deployed environment: it makes every payment look successful.
    ALLOW_MOCK_PAYMENTS: bool = os.getenv("ALLOW_MOCK_PAYMENTS", "false").lower() == "true"
    # Explicit opt-in for placeholder output where no real implementation exists yet: a fixed transcript, fixed
    # caption text, fake translations and simulated silence cuts. Development and tests only: when on, users are
    # shown invented content as if it were real.
    ALLOW_PLACEHOLDER_AI: bool = os.getenv("ALLOW_PLACEHOLDER_AI", "false").lower() == "true"

    # --------------------------------------------------------------------------
    # 11. AI Video Studio & Sandbox Pilot Controls (AI-V6 Phase 4.1)
    # --------------------------------------------------------------------------
    AI_VIDEO_LIVE_PILOT_ENABLED: bool = os.getenv("AI_VIDEO_LIVE_PILOT_ENABLED", "false").lower() == "true"
    AI_VIDEO_ACTIVATED_PROVIDER: str = os.getenv("AI_VIDEO_ACTIVATED_PROVIDER", "none").lower()
    AI_VIDEO_EMERGENCY_SHUTDOWN: bool = os.getenv("AI_VIDEO_EMERGENCY_SHUTDOWN", "false").lower() == "true"
    PILOT_MAX_BUDGET_USD: Decimal = Decimal(os.getenv("PILOT_MAX_BUDGET_USD", "10.00"))
    RUNWAY_API_KEY: Optional[str] = load_runtime_secret("RUNWAY_API_KEY", "RUNWAY_API_KEY_FILE", "/run/secrets/runway_api_key")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore"
    )

    def validate_production_config(self, strict_checks: bool = False) -> None:
        """
        Enforces security and connection validation for production and staging environments.
        Never displays or logs actual secret values.
        """
        if self.ENVIRONMENT in ("production", "staging"):
            insecure_defaults = [
                "dev-super-secret-key-change-in-production-1234567890",
                "secret",
                "changeme",
                "default",
                "password",
                "admin",
                "test",
            ]
            if self.SECRET_KEY in insecure_defaults or len(self.SECRET_KEY) < 32:
                raise ValueError(
                    "CRITICAL SECURITY ERROR: Running in production with an insecure or default SECRET_KEY! "
                    "Set a cryptographically random SECRET_KEY with at least 32 characters."
                )

        if self.ENVIRONMENT == "production":
            is_strict = (
                strict_checks 
                or os.getenv("STRICT_PROD_VALIDATION", "false").lower() == "true" 
                or (not os.getenv("PYTEST_CURRENT_TEST"))
            )

            if is_strict:
                # 1. Database validation (Must be PostgreSQL)
                if "sqlite" in self.DATABASE_URL.lower():
                    raise ValueError(
                        "CRITICAL SECURITY ERROR: Running in production requires PostgreSQL. "
                        "SQLite is not permitted in production."
                    )

                # 2. Authentication enforcement
                if not self.REQUIRE_AUTH:
                    raise ValueError(
                        "CRITICAL SECURITY ERROR: Running in production requires REQUIRE_AUTH=true. "
                        "Unauthenticated mode is strictly forbidden."
                    )

                # 3. Object Storage enforcement
                if self.USE_LOCAL_STORAGE_FALLBACK and not os.getenv("ALLOW_LOCAL_STORAGE_IN_PRODUCTION"):
                    raise ValueError(
                        "CRITICAL CONFIGURATION ERROR: Running in production requires cloud object storage (S3/MinIO). "
                        "USE_LOCAL_STORAGE_FALLBACK must be false."
                    )
                if not self.USE_LOCAL_STORAGE_FALLBACK:
                    if not self.S3_ACCESS_KEY or not self.S3_SECRET_KEY or self.S3_ACCESS_KEY == "minioadmin":
                        raise ValueError(
                            "CRITICAL CONFIGURATION ERROR: S3 credentials are missing or default in production. "
                            "Valid S3_ACCESS_KEY and S3_SECRET_KEY are required."
                        )

                # 4. Webhook cryptographic secret validation
                if self.PAYMENT_WEBHOOK_SECRET in ("dev-webhook-secret-key-123", "default", "secret"):
                    raise ValueError(
                        "CRITICAL SECURITY ERROR: Running in production with default PAYMENT_WEBHOOK_SECRET! "
                        "Set a cryptographically secure webhook secret."
                    )

                # 4b. Mock payment responses make every payment look successful
                if self.ALLOW_MOCK_PAYMENTS:
                    raise ValueError(
                        "CRITICAL SECURITY ERROR: ALLOW_MOCK_PAYMENTS must be false in production."
                    )

                # 4c. Placeholder AI output presents invented content as real
                if self.ALLOW_PLACEHOLDER_AI:
                    raise ValueError(
                        "CRITICAL SECURITY ERROR: ALLOW_PLACEHOLDER_AI must be false in production."
                    )

                # 5. CORS origins validation (no wildcard allowed in production)
                if "*" in self.CORS_ORIGINS:
                    raise ValueError(
                        "CRITICAL SECURITY ERROR: Wildcard '*' CORS origin is not permitted in production."
                    )
                if self.CORS_ORIGIN_REGEX:
                    # A regex that accepts an arbitrary third-party subdomain is a wildcard in disguise.
                    probe = "https://cors-probe-not-ours.vercel.app"
                    try:
                        too_broad = re.match(self.CORS_ORIGIN_REGEX, probe) is not None
                    except re.error as ex:
                        raise ValueError(f"CRITICAL CONFIGURATION ERROR: Invalid CORS_ORIGIN_REGEX: {ex}")
                    if too_broad:
                        raise ValueError(
                            "CRITICAL SECURITY ERROR: CORS_ORIGIN_REGEX matches arbitrary third-party "
                            "origins. Scope it to your own team/project domains."
                        )

    @model_validator(mode="after")
    def validate_ai_video_and_sandbox_settings(self) -> "Settings":
        """
        AI-V6 Phase 4.1 Sandbox safety controls and fail-closed validation:
        - Missing or blank provider normalizes safely.
        - Invalid provider selections fail closed.
        - Single provider enforcement.
        - Disallow live providers when AI_VIDEO_LIVE_PILOT_ENABLED is False.
        - Emergency shutdown overrides all activations.
        - Enforces sandbox environment isolation from production infrastructure.
        """
        # 1. Normalize activated provider
        if self.AI_VIDEO_ACTIVATED_PROVIDER:
            self.AI_VIDEO_ACTIVATED_PROVIDER = self.AI_VIDEO_ACTIVATED_PROVIDER.strip().lower()
        else:
            self.AI_VIDEO_ACTIVATED_PROVIDER = "none"

        allowed_providers = {"none", "mock", "runway", "google_gemini", "google"}
        if self.AI_VIDEO_ACTIVATED_PROVIDER not in allowed_providers:
            raise ValueError(
                f"CRITICAL CONFIGURATION ERROR: Invalid AI_VIDEO_ACTIVATED_PROVIDER '{self.AI_VIDEO_ACTIVATED_PROVIDER}'. "
                f"Allowed values are: {sorted(list(allowed_providers))}."
            )

        # 2. Fail-closed: Disallow live providers if live pilot is disabled
        if not self.AI_VIDEO_LIVE_PILOT_ENABLED and self.AI_VIDEO_ACTIVATED_PROVIDER in ("runway", "google_gemini", "google"):
            raise ValueError(
                f"CRITICAL CONFIGURATION ERROR: Live provider '{self.AI_VIDEO_ACTIVATED_PROVIDER}' cannot be activated "
                f"when AI_VIDEO_LIVE_PILOT_ENABLED is False. Fail-closed safety protection enforced."
            )

        # 3. Budget ceiling validation
        if self.PILOT_MAX_BUDGET_USD < Decimal("0.00"):
            raise ValueError("CRITICAL CONFIGURATION ERROR: PILOT_MAX_BUDGET_USD cannot be negative.")

        # 4. Sandbox isolation validation
        if self.ENVIRONMENT == "sandbox":
            self.validate_sandbox_isolation()

        return self

    def validate_sandbox_isolation(self) -> None:
        """
        Enforces sandbox environment isolation against accidental production targeting (AI-V6 Phase 4.1.1 F-09).
        Guards production database, Redis, and S3 media buckets using strict hostname allowlisting.
        Usernames, passwords, database names, or query parameters cannot influence hostname validation.
        """
        ALLOWED_SANDBOX_HOSTS = {
            "localhost",
            "127.0.0.1",
            "::1",
            "postgres-sandbox",
            "redis-sandbox",
            "minio",
        }

        # 1. Database Host Isolation
        if "sqlite" not in self.DATABASE_URL.lower():
            try:
                parsed_db = urlsplit(self.DATABASE_URL)
                db_host = parsed_db.hostname
                if not db_host:
                    raise ValueError("Could not extract valid hostname from DATABASE_URL.")
                db_host_clean = db_host.strip().lower()
                if db_host_clean not in ALLOWED_SANDBOX_HOSTS:
                    raise ValueError(
                        f"Sandbox environment cannot target production database or unauthorized host. "
                        f"Unauthorized database host '{db_host}'. "
                        f"Allowed sandbox database hosts: {sorted(list(ALLOWED_SANDBOX_HOSTS))}."
                    )
                db_path = (parsed_db.path or "").strip("/").lower()
                if db_path in ("omnicut_prod", "omnicut_production", "production"):
                    raise ValueError(f"Sandbox environment cannot target production database name '{db_path}'.")
            except ValueError as ve:
                raise ValueError(f"CRITICAL ISOLATION ERROR: Sandbox database validation failed: {ve}")
            except Exception as e:
                raise ValueError(f"CRITICAL ISOLATION ERROR: Malformed DATABASE_URL in sandbox: {e}")

        # 2. Redis Host Isolation
        try:
            parsed_redis = urlsplit(self.REDIS_URL)
            redis_host = parsed_redis.hostname
            if not redis_host:
                raise ValueError("Could not extract valid hostname from REDIS_URL.")
            redis_host_clean = redis_host.strip().lower()
            if redis_host_clean not in ALLOWED_SANDBOX_HOSTS:
                raise ValueError(
                    f"Sandbox environment cannot target production Redis or unauthorized host. "
                    f"Unauthorized Redis host '{redis_host}'. "
                    f"Allowed sandbox Redis hosts: {sorted(list(ALLOWED_SANDBOX_HOSTS))}."
                )
        except ValueError as ve:
            raise ValueError(f"CRITICAL ISOLATION ERROR: Sandbox Redis validation failed: {ve}")
        except Exception as e:
            raise ValueError(f"CRITICAL ISOLATION ERROR: Malformed REDIS_URL in sandbox: {e}")

        # 3. Object Storage Isolation
        prod_bucket_markers = ["omnicut-media-prod", "omnicut-prod-media", "omnicut-production-media", "omnicut-production"]
        if self.S3_BUCKET_NAME.lower() in prod_bucket_markers:
            raise ValueError(
                f"CRITICAL ISOLATION ERROR: Sandbox environment cannot use production S3 bucket '{self.S3_BUCKET_NAME}'."
            )

        if not self.USE_LOCAL_STORAGE_FALLBACK:
            if not self.S3_ENDPOINT_URL:
                raise ValueError("CRITICAL ISOLATION ERROR: S3_ENDPOINT_URL required when USE_LOCAL_STORAGE_FALLBACK is False in sandbox.")
            try:
                parsed_s3 = urlsplit(self.S3_ENDPOINT_URL)
                s3_host = parsed_s3.hostname
                if not s3_host:
                    raise ValueError("Could not extract valid hostname from S3_ENDPOINT_URL.")
                s3_host_clean = s3_host.strip().lower()
                if s3_host_clean not in ALLOWED_SANDBOX_HOSTS:
                    raise ValueError(
                        f"Unauthorized S3 storage host '{s3_host}'. "
                        f"Allowed sandbox S3 hosts: {sorted(list(ALLOWED_SANDBOX_HOSTS))}."
                    )
            except ValueError as ve:
                raise ValueError(f"CRITICAL ISOLATION ERROR: Sandbox S3 validation failed: {ve}")
            except Exception as e:
                raise ValueError(f"CRITICAL ISOLATION ERROR: Malformed S3_ENDPOINT_URL in sandbox: {e}")

    @property
    def is_emergency_shutdown(self) -> bool:
        """Indicates if emergency shutdown is active."""
        return self.AI_VIDEO_EMERGENCY_SHUTDOWN

    @property
    def effective_activated_provider(self) -> str:
        """
        Returns the active provider after applying safety overrides:
        1. Emergency shutdown forces 'none'.
        2. Disabled live pilot restricts to 'mock' or 'none'.
        """
        if self.AI_VIDEO_EMERGENCY_SHUTDOWN:
            return "none"
        if not self.AI_VIDEO_LIVE_PILOT_ENABLED:
            return "mock" if self.AI_VIDEO_ACTIVATED_PROVIDER == "mock" else "none"
        return self.AI_VIDEO_ACTIVATED_PROVIDER


settings = Settings()
