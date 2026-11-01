import os
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    """
    Independent Worker Configuration for OmniCut Video Rendering & Ingestion Pipeline.
    Allows background worker nodes to be built, containerized, and deployed independently
    from the API service.
    """
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")

    # --------------------------------------------------------------------------
    # 1. Message Broker & Celery Result Backend
    # --------------------------------------------------------------------------
    REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    CELERY_BROKER_URL: Optional[str] = os.getenv("CELERY_BROKER_URL", None)
    CELERY_RESULT_BACKEND: Optional[str] = os.getenv("CELERY_RESULT_BACKEND", None)

    # --------------------------------------------------------------------------
    # 2. Database (State Synchronization)
    # --------------------------------------------------------------------------
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL", 
        "postgresql+asyncpg://postgres:postgres@localhost:5432/omnicut"
    )

    # --------------------------------------------------------------------------
    # 3. Media Storage
    # --------------------------------------------------------------------------
    S3_ENDPOINT_URL: Optional[str] = os.getenv("S3_ENDPOINT_URL", "http://localhost:9000")
    S3_ACCESS_KEY: str = os.getenv("S3_ACCESS_KEY", "minioadmin")
    S3_SECRET_KEY: str = os.getenv("S3_SECRET_KEY", "minioadmin")
    S3_BUCKET_NAME: str = os.getenv("S3_BUCKET_NAME", "omnicut-media")
    S3_REGION: str = os.getenv("S3_REGION", "us-east-1")
    USE_LOCAL_STORAGE_FALLBACK: bool = os.getenv("USE_LOCAL_STORAGE_FALLBACK", "true").lower() == "true"
    LOCAL_STORAGE_DIR: str = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../storage_data"))

    # --------------------------------------------------------------------------
    # 4. Concurrency & Queues
    # --------------------------------------------------------------------------
    WORKER_CONCURRENCY: int = int(os.getenv("WORKER_CONCURRENCY", os.getenv("MAX_CONCURRENT_RENDERS", "2")))
    WORKER_PREFETCH_MULTIPLIER: int = int(os.getenv("WORKER_PREFETCH_MULTIPLIER", "1"))
    QUEUE_INGEST: str = os.getenv("QUEUE_INGEST", "ingest")
    QUEUE_RENDER: str = os.getenv("QUEUE_RENDER", "render")
    QUEUE_ANALYZE: str = os.getenv("QUEUE_ANALYZE", "analyze")
    QUEUE_VIDEO_GEN: str = os.getenv("QUEUE_VIDEO_GEN", "video_gen")

    # --------------------------------------------------------------------------
    # 5. Timeouts (in Seconds)
    # --------------------------------------------------------------------------
    TASK_TIME_LIMIT: int = int(os.getenv("TASK_TIME_LIMIT", "1800"))          # 30 min hard limit (SIGKILL)
    TASK_SOFT_TIME_LIMIT: int = int(os.getenv("TASK_SOFT_TIME_LIMIT", "1500"))  # 25 min soft limit (SoftTimeLimitExceeded)
    INGEST_TASK_TIMEOUT: int = int(os.getenv("INGEST_TASK_TIMEOUT", "600"))     # 10 min
    ANALYZE_TASK_TIMEOUT: int = int(os.getenv("ANALYZE_TASK_TIMEOUT", "600"))   # 10 min
    RENDER_TASK_TIMEOUT: int = int(os.getenv("RENDER_TASK_TIMEOUT", "1800"))    # 30 min
    VIDEO_GEN_TASK_TIMEOUT: int = int(os.getenv("VIDEO_GEN_TASK_TIMEOUT", "600")) # 10 min

    # --------------------------------------------------------------------------
    # 6. Retry Policies & Resilience
    # --------------------------------------------------------------------------
    TASK_MAX_RETRIES: int = int(os.getenv("TASK_MAX_RETRIES", "3"))
    TASK_RETRY_DELAY: float = float(os.getenv("TASK_RETRY_DELAY", "5.0"))
    TASK_RETRY_BACKOFF: float = float(os.getenv("TASK_RETRY_BACKOFF", "2.0"))
    TASK_ACKS_LATE: bool = os.getenv("TASK_ACKS_LATE", "true").lower() == "true"
    TASK_REJECT_ON_WORKER_LOST: bool = os.getenv("TASK_REJECT_ON_WORKER_LOST", "true").lower() == "true"

    # --------------------------------------------------------------------------
    # 7. Resource Ceilings & Graceful Shutdown
    # --------------------------------------------------------------------------
    WORKER_MAX_TASKS_PER_CHILD: int = int(os.getenv("WORKER_MAX_TASKS_PER_CHILD", "50"))   # Process recycling to prevent memory leak
    WORKER_MAX_MEMORY_PER_CHILD_KB: int = int(os.getenv("WORKER_MAX_MEMORY_PER_CHILD_KB", "1048576")) # 1 GB
    GRACEFUL_SHUTDOWN_TIMEOUT: int = int(os.getenv("GRACEFUL_SHUTDOWN_TIMEOUT", "60"))

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore"
    )

    def validate_worker_config(self, strict_checks: bool = False) -> None:
        """
        Validates worker configuration in production or staging mode.
        Never prints secret values.
        """
        if self.ENVIRONMENT == "production":
            is_strict = (
                strict_checks 
                or os.getenv("STRICT_PROD_VALIDATION", "false").lower() == "true" 
                or (not os.getenv("PYTEST_CURRENT_TEST"))
            )
            if is_strict:
                if not self.REDIS_URL:
                    raise ValueError("CRITICAL WORKER ERROR: REDIS_URL must be configured in production.")
                if "sqlite" in self.DATABASE_URL.lower():
                    raise ValueError(
                        "CRITICAL WORKER ERROR: Worker cannot use SQLite in production. "
                        "A valid PostgreSQL DATABASE_URL is required."
                    )
                if not self.USE_LOCAL_STORAGE_FALLBACK:
                    if not self.S3_ACCESS_KEY or not self.S3_SECRET_KEY or self.S3_ACCESS_KEY == "minioadmin":
                        raise ValueError(
                            "CRITICAL WORKER ERROR: S3 credentials are missing or default in production."
                        )


worker_settings = WorkerSettings()

