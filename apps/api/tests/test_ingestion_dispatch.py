"""Ingestion dispatch: queued to Celery when enabled, in-process otherwise or on broker failure."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.api.src.api.v1.assets import dispatch_ingestion
from apps.api.src.core.config import settings


def _fixtures():
    asset = SimpleNamespace(id="asset-1")
    job = SimpleNamespace(id="job-1", status="processing", progress_percentage=10, result_data={})
    db = MagicMock()
    db.commit = AsyncMock()
    return asset, job, db


@pytest.mark.asyncio
async def test_celery_enabled_queues_and_skips_inline_ingestion():
    asset, job, db = _fixtures()
    with patch.object(settings, "ENABLE_CELERY", True), \
         patch("apps.worker.src.tasks.ingest.process_asset_pipeline.apply_async") as queued, \
         patch("apps.worker.src.tasks.ingest.run_ingestion_sync", new_callable=AsyncMock) as inline:
        await dispatch_ingestion(asset, job, db)

    queued.assert_called_once()
    assert queued.call_args.kwargs["args"] == ["asset-1", "job-1"]
    inline.assert_not_awaited()
    assert job.status == "queued"
    db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_broker_failure_falls_back_to_inline_ingestion():
    asset, job, db = _fixtures()
    with patch.object(settings, "ENABLE_CELERY", True), \
         patch("apps.worker.src.tasks.ingest.process_asset_pipeline.apply_async",
               side_effect=ConnectionError("redis down")), \
         patch("apps.worker.src.tasks.ingest.run_ingestion_sync", new_callable=AsyncMock) as inline:
        await dispatch_ingestion(asset, job, db)

    inline.assert_awaited_once_with("asset-1", "job-1", db)
    assert job.status == "processing"  # untouched: inline path owns status updates


@pytest.mark.asyncio
async def test_celery_disabled_runs_inline_without_touching_broker():
    asset, job, db = _fixtures()
    with patch.object(settings, "ENABLE_CELERY", False), \
         patch("apps.worker.src.tasks.ingest.process_asset_pipeline.apply_async") as queued, \
         patch("apps.worker.src.tasks.ingest.run_ingestion_sync", new_callable=AsyncMock) as inline:
        await dispatch_ingestion(asset, job, db)

    queued.assert_not_called()
    inline.assert_awaited_once_with("asset-1", "job-1", db)
