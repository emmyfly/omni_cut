import os
import pytest
from unittest.mock import patch

from apps.api.src.core.config import Settings
from apps.worker.src.config import WorkerSettings
from apps.worker.src.celery_app import celery_app


def test_development_configuration_defaults():
    """Development configuration allows rapid local iteration without cloud dependencies."""
    dev_settings = Settings(
        ENVIRONMENT="development",
        REQUIRE_AUTH=False,
        USE_LOCAL_STORAGE_FALLBACK=True,
        AI_PROVIDER="mock"
    )
    assert dev_settings.ENVIRONMENT == "development"
    assert dev_settings.DEBUG is False or dev_settings.DEBUG is True
    assert dev_settings.USE_LOCAL_STORAGE_FALLBACK is True
    assert dev_settings.DB_POOL_PRE_PING is True
    assert "localhost" in dev_settings.CORS_ORIGINS[0]
    # In development, validate_production_config does not raise on SQLite or dev keys
    dev_settings.validate_production_config()


def test_test_configuration_settings():
    """Test configuration operates cleanly with fast ceilings."""
    test_settings = Settings(
        ENVIRONMENT="test",
        REQUIRE_AUTH=False,
        RATE_LIMIT_ENABLED=False,
        USE_LOCAL_STORAGE_FALLBACK=True,
        AI_PROVIDER="mock"
    )
    assert test_settings.ENVIRONMENT == "test"
    assert test_settings.RATE_LIMIT_ENABLED is False
    assert test_settings.AI_PROVIDER == "mock"
    test_settings.validate_production_config()


def test_production_rejects_insecure_secret_key():
    """Production configuration strictly rejects default or short SECRET_KEY."""
    prod_settings = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="dev-super-secret-key-change-in-production-1234567890",
    )
    with pytest.raises(ValueError, match="CRITICAL SECURITY ERROR.*insecure or default SECRET_KEY"):
        prod_settings.validate_production_config()

    short_secret_settings = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="short-secret-key",
    )
    with pytest.raises(ValueError, match="CRITICAL SECURITY ERROR.*insecure or default SECRET_KEY"):
        short_secret_settings.validate_production_config()


def test_production_rejects_sqlite_database():
    """Production configuration forbids SQLite and requires PostgreSQL."""
    prod_settings = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="a" * 48,
        REQUIRE_AUTH=True,
        DATABASE_URL="sqlite+aiosqlite:///./omnicut_prod.db",
        USE_LOCAL_STORAGE_FALLBACK=False,
        S3_ACCESS_KEY="valid_s3_key",
        S3_SECRET_KEY="valid_s3_secret",
        S3_BUCKET_NAME="omnicut-prod-media",
        PAYMENT_WEBHOOK_SECRET="strong-cryptographic-webhook-secret-48chars",
        CORS_ORIGINS=["https://app.omnicut.africa"]
    )
    with pytest.raises(ValueError, match="CRITICAL SECURITY ERROR.*Running in production requires PostgreSQL"):
        prod_settings.validate_production_config(strict_checks=True)


def test_production_rejects_unauthenticated_mode():
    """Production configuration strictly forbids unauthenticated REQUIRE_AUTH=false."""
    prod_settings = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="a" * 48,
        REQUIRE_AUTH=False,
        DATABASE_URL="postgresql+asyncpg://user:pass@localhost:5432/omnicut",
        USE_LOCAL_STORAGE_FALLBACK=False,
        S3_ACCESS_KEY="valid_s3_key",
        S3_SECRET_KEY="valid_s3_secret",
        S3_BUCKET_NAME="omnicut-prod-media",
        PAYMENT_WEBHOOK_SECRET="strong-cryptographic-webhook-secret-48chars",
        CORS_ORIGINS=["https://app.omnicut.africa"]
    )
    with pytest.raises(ValueError, match="CRITICAL SECURITY ERROR.*Running in production requires REQUIRE_AUTH=true"):
        prod_settings.validate_production_config(strict_checks=True)


def test_production_rejects_wildcard_cors():
    """Production configuration forbids wildcard '*' CORS origin."""
    prod_settings = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="a" * 48,
        REQUIRE_AUTH=True,
        DATABASE_URL="postgresql+asyncpg://user:pass@localhost:5432/omnicut",
        USE_LOCAL_STORAGE_FALLBACK=False,
        S3_ACCESS_KEY="valid_s3_key",
        S3_SECRET_KEY="valid_s3_secret",
        S3_BUCKET_NAME="omnicut-prod-media",
        PAYMENT_WEBHOOK_SECRET="strong-cryptographic-webhook-secret-48chars",
        CORS_ORIGINS=["*"]
    )
    with pytest.raises(ValueError, match="CRITICAL SECURITY ERROR.*Wildcard.*CORS origin is not permitted"):
        prod_settings.validate_production_config(strict_checks=True)


def test_production_valid_configuration_passes():
    """Valid production settings pass all validation checks without error."""
    valid_prod = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="e4b2d3c1" * 8,  # 64 chars
        REQUIRE_AUTH=True,
        DATABASE_URL="postgresql+asyncpg://user:pass@db-cluster.internal:5432/omnicut",
        USE_LOCAL_STORAGE_FALLBACK=False,
        S3_ACCESS_KEY="AKIA_PROD_ACCESS_KEY",
        S3_SECRET_KEY="PROD_SECRET_KEY_NOT_DEFAULT",
        S3_BUCKET_NAME="omnicut-production-media",
        PAYMENT_WEBHOOK_SECRET="cryptographic-webhook-secret-production-key",
        CORS_ORIGINS=["https://app.omnicut.africa"]
    )
    # Should execute cleanly
    valid_prod.validate_production_config(strict_checks=True)


def test_worker_independent_configuration_and_celery_queues():
    """Worker configuration operates independently and configures Celery queues."""
    worker_cfg = WorkerSettings(
        ENVIRONMENT="development",
        WORKER_CONCURRENCY=3,
        QUEUE_INGEST="ingest_q",
        QUEUE_RENDER="render_q",
        QUEUE_ANALYZE="analyze_q",
        TASK_TIME_LIMIT=900
    )
    assert worker_cfg.WORKER_CONCURRENCY == 3
    assert worker_cfg.QUEUE_INGEST == "ingest_q"
    assert worker_cfg.QUEUE_RENDER == "render_q"
    assert worker_cfg.QUEUE_ANALYZE == "analyze_q"
    assert worker_cfg.TASK_TIME_LIMIT == 900

    # Verify celery app has registered routes and tasks
    assert "ingest" in celery_app.conf.task_routes["apps.worker.src.tasks.ingest.*"]["queue"]
    assert "render" in celery_app.conf.task_routes["apps.worker.src.tasks.render.*"]["queue"]
    assert "analyze" in celery_app.conf.task_routes["apps.worker.src.tasks.analyze.*"]["queue"]
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert celery_app.conf.task_acks_late is True

