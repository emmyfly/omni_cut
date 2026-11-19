import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

from apps.api.src.core.config import settings
from apps.api.src.core.logging_sanitizer import SecretRedactionFilter, redact_secrets
from apps.api.src.db.session import init_db, get_db, describe_db_failure, AsyncSessionLocal
from apps.api.src.db import schema_check
from apps.api.src.services.job_recovery import recover_jobs_after_restart, run_job_reaper
from apps.api.src.services.storage_service import get_storage_service, StorageUnavailableError
from apps.api.src.api.v1.auth import router as auth_router
from apps.api.src.api.v1.projects import router as projects_router
from apps.api.src.api.v1.assets import router as assets_router
from apps.api.src.api.v1.timelines import router as timelines_router
from apps.api.src.api.v1.jobs import router as jobs_router
from apps.api.src.api.v1.edits import router as edits_router
from apps.api.src.api.v1.payments import router as payments_router
from apps.api.src.api.v1.templates import router as templates_router
from apps.api.src.api.v1.branding import router as branding_router
from apps.api.src.api.v1.usage import router as usage_router
from apps.api.src.api.v1.localization import router as localization_router
from apps.api.src.api.v1.observability import router as observability_router
from apps.api.src.api.v1.ai_video import router as ai_video_router


class JsonFormatter(logging.Formatter):
    """Structured JSON formatter for production and staging observability."""
    def format(self, record: logging.LogRecord) -> str:
        log_obj = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "name": record.name,
            "message": record.getMessage(),
        }
        if record.exc_text:
            log_obj["exception"] = redact_secrets(record.exc_text)
        elif record.exc_info:
            log_obj["exception"] = redact_secrets(self.formatException(record.exc_info))
        return json.dumps(log_obj)


def configure_logging():
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
    handler = logging.StreamHandler()
    if settings.LOG_FORMAT.lower() == "json":
        formatter = JsonFormatter(datefmt="%Y-%m-%dT%H:%M:%SZ")
    else:
        formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    handler.setFormatter(formatter)
    
    redaction_filter = SecretRedactionFilter()
    handler.addFilter(redaction_filter)

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    for h in list(root_logger.handlers):
        root_logger.removeHandler(h)
    root_logger.addHandler(handler)
    root_logger.addFilter(redaction_filter)


configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Enforce production configuration validation
    settings.validate_production_config(strict_checks=(settings.ENVIRONMENT == "production"))
    logger.info(f"Initializing OmniCut ({settings.ENVIRONMENT} mode)...")
    try:
        await init_db()
    except Exception as ex:
        # Fail the deploy, but say why in plain language (host only, no credentials).
        logger.critical(describe_db_failure(ex))
        raise
    if not settings.USE_LOCAL_STORAGE_FALLBACK:
        try:
            await get_storage_service().ensure_ready()  # one-time bucket setup, off the request path
        except Exception as ex:
            logger.error(f"Storage startup check failed ({type(ex).__name__}); requests will report 503 until it recovers.")
    if settings.USE_LOCAL_STORAGE_FALLBACK and settings.ENVIRONMENT not in ("development", "test"):
        logger.warning(
            "Storage: LOCAL DISK in a deployed environment. Uploads are lost whenever the container "
            "is redeployed. Set USE_LOCAL_STORAGE_FALLBACK=false and configure S3_* for real storage."
        )
    # create_all never alters existing tables: say so loudly if the live schema is behind the models.
    schema = await schema_check.get_schema_status(force=True)
    if schema["status"] == "drift":
        logger.critical(
            "Database schema is behind the models and queries will fail: "
            + "; ".join(schema["issues"])
            + ". Apply a migration (see docs/database_migrations.md)."
        )

    # Jobs that run inside this process cannot survive a restart: fail what the last run left behind
    # (only jobs recorded as running inline; jobs in a Celery worker are left alone).
    if settings.JOB_RECOVER_ON_STARTUP:
        try:
            async with AsyncSessionLocal() as db:
                await recover_jobs_after_restart(db)
        except Exception as ex:
            logger.error(f"Startup job recovery failed ({type(ex).__name__}): {ex}")

    reaper_stop = asyncio.Event()
    reaper_task = None
    if settings.JOB_REAPER_ENABLED:
        reaper_task = asyncio.create_task(
            run_job_reaper(reaper_stop, interval_seconds=settings.JOB_REAPER_INTERVAL_SECONDS)
        )

    logger.info("OmniCut API Server startup completed.")
    yield
    reaper_stop.set()
    if reaper_task:
        try:
            await asyncio.wait_for(reaper_task, timeout=5)
        except Exception:
            reaper_task.cancel()
    logger.info("OmniCut API Server shutdown.")


# In production without debug, interactive API docs can be disabled for reduced attack surface
docs_url = settings.DOCS_URL if (settings.ENVIRONMENT != "production" or settings.DEBUG) else None
redoc_url = settings.REDOC_URL if (settings.ENVIRONMENT != "production" or settings.DEBUG) else None
openapi_url = settings.OPENAPI_URL if (settings.ENVIRONMENT != "production" or settings.DEBUG) else None

app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=openapi_url,
    docs_url=docs_url,
    redoc_url=redoc_url,
    lifespan=lifespan
)

@app.exception_handler(StorageUnavailableError)
async def storage_unavailable_handler(request: Request, exc: StorageUnavailableError):
    return JSONResponse(status_code=503, content={"detail": "Storage is temporarily unavailable."})


# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.effective_cors_origins,
    allow_origin_regex=settings.CORS_ORIGIN_REGEX,
    allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount API Routers
app.include_router(auth_router, prefix=settings.API_V1_STR)
app.include_router(projects_router, prefix=settings.API_V1_STR)
app.include_router(assets_router, prefix=settings.API_V1_STR)
app.include_router(timelines_router, prefix=settings.API_V1_STR)
app.include_router(jobs_router, prefix=settings.API_V1_STR)
app.include_router(edits_router, prefix=settings.API_V1_STR)
app.include_router(payments_router, prefix=settings.API_V1_STR)
app.include_router(templates_router, prefix=settings.API_V1_STR)
app.include_router(branding_router, prefix=settings.API_V1_STR)
app.include_router(usage_router, prefix=settings.API_V1_STR)
app.include_router(localization_router, prefix=settings.API_V1_STR)
app.include_router(observability_router, prefix=settings.API_V1_STR)
app.include_router(ai_video_router, prefix=settings.API_V1_STR)


@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "healthy",
        "service": settings.PROJECT_NAME,
        "api_version": "v1"
    }


@app.get("/health/ready", tags=["Health"])
async def readiness_check(db: AsyncSession = Depends(get_db)):
    try:
        await db.execute(text("SELECT 1"))
    except Exception as ex:
        logger.error(f"Readiness probe failed: {ex}")
        raise HTTPException(status_code=503, detail="Database connection unavailable")

    if settings.USE_LOCAL_STORAGE_FALLBACK:
        storage_state = "local"
    else:
        try:
            healthy = await get_storage_service().is_healthy()
        except StorageUnavailableError:
            healthy = False
        if not healthy:
            raise HTTPException(status_code=503, detail="Object storage unavailable")
        storage_state = "connected"

    return {
        "status": "ready",
        "database": "connected",
        "storage": storage_state,
        # Reported, but never fails readiness: a missing column breaks some queries, not the whole service.
        "schema": await schema_check.get_schema_status(),
        "service": settings.PROJECT_NAME,
    }


@app.get("/", tags=["Root"])
async def root():
    return {
        "message": f"Welcome to {settings.PROJECT_NAME} API",
        "documentation": f"{settings.API_V1_STR}/docs" if docs_url else "Disabled in production"
    }
