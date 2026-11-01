import os
import json
from typing import List, Optional, Any
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
    ]
    CORS_ALLOW_CREDENTIALS: bool = True

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> List[str]:
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return []
            if v.startswith("[") and v.endswith("]"):
                try:
                    return json.loads(v)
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
    ALLOWED_VIDEO_EXTENSIONS: List[str] = [".mp4", ".mov", ".webm", ".mkv"]
    ALLOWED_VIDEO_MIME_TYPES: List[str] = [
        "video/mp4",
        "video/quicktime",
        "video/webm",
        "video/x-matroska",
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

                # 5. CORS origins validation (no wildcard allowed in production)
                if "*" in self.CORS_ORIGINS:
                    raise ValueError(
                        "CRITICAL SECURITY ERROR: Wildcard '*' CORS origin is not permitted in production."
                    )


settings = Settings()
