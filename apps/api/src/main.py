import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from apps.api.src.core.config import settings
from apps.api.src.db.session import init_db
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Enforce production configuration validation
    settings.validate_production_config()
    logger.info(f"Initializing OmniCut ({settings.ENVIRONMENT} mode)...")
    await init_db()
    logger.info("OmniCut API Server startup completed.")
    yield
    logger.info("OmniCut API Server shutdown.")


app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    docs_url=f"{settings.API_V1_STR}/docs",
    redoc_url=f"{settings.API_V1_STR}/redoc",
    lifespan=lifespan
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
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


@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "healthy",
        "service": settings.PROJECT_NAME,
        "api_version": "v1"
    }


@app.get("/", tags=["Root"])
async def root():
    return {
        "message": f"Welcome to {settings.PROJECT_NAME} API",
        "documentation": f"{settings.API_V1_STR}/docs"
    }

