import os
import tempfile
import asyncio
import logging
from sqlalchemy import select
from apps.worker.src.celery_app import celery_app
from apps.worker.src.media.ffmpeg_builder import FFmpegEngine, FFmpegError
from apps.worker.src.media.offload import run_blocking
from apps.worker.src.media.playback import browser_can_play_directly
from apps.api.src.db.session import AsyncSessionLocal
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.job import Job
from apps.api.src.services.storage_service import get_storage_service

logger = logging.getLogger(__name__)


async def run_ingestion_logic(asset_id: str, job_id: str, session=None):
    close_session = False
    asset = None
    job = None
    if session is None:
        session = AsyncSessionLocal()
        close_session = True

    try:
        stmt = select(Asset).where(Asset.id == asset_id)
        result = await session.execute(stmt)
        asset = result.scalar_one_or_none()
        if not asset:
            logger.error(f"Asset {asset_id} not found")
            return

        j_stmt = select(Job).where(Job.id == job_id)
        j_result = await session.execute(j_stmt)
        job = j_result.scalar_one_or_none()
        if job:
            job.status = "processing"
            job.progress_percentage = 15
            await session.commit()

        storage = get_storage_service()

        with tempfile.TemporaryDirectory() as temp_dir:
            raw_input_path = os.path.join(temp_dir, f"raw_{asset.file_name}")
            await storage.download_to_file(asset.storage_key, raw_input_path)

            is_image = (
                (asset.mime_type and asset.mime_type.startswith("image/")) or
                any(asset.file_name.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp", ".gif"])
            )

            # Step 1: Probe metadata
            logger.info(f"Running ffprobe inspection on asset {asset_id} (is_image={is_image})")
            probe_info = await run_blocking(FFmpegEngine.inspect, raw_input_path)
            if not is_image and not probe_info.get("video_codec") and not probe_info.get("audio_codec"):
                raise FFmpegError("The file does not contain valid video or audio streams.")

            if job:
                job.progress_percentage = 30
                await session.commit()

            # Step 2: Generate thumbnail
            thumb_filename = f"{asset.id}_thumb.jpg"
            local_thumb_path = os.path.join(temp_dir, thumb_filename)
            thumb_storage_key = None
            try:
                logger.info(f"Generating thumbnail for asset {asset_id}")
                await run_blocking(FFmpegEngine.generate_thumbnail, raw_input_path, local_thumb_path)
                thumb_storage_key = f"projects/{asset.project_id or 'library'}/thumbs/{thumb_filename}"
                await storage.save_local_file(thumb_storage_key, local_thumb_path, content_type="image/jpeg")
            except Exception as thumb_err:
                logger.warning(f"Thumbnail generation skipped: {thumb_err}")

            proxy_storage_key = None
            waveform_data = None
            waveform_storage_key = None

            if not is_image:
                # Step 3: Generate a 720p proxy, unless the original already plays well in a browser
                # (then the editor streams the original; see media/playback.py for why)
                proxy_filename = f"{asset.id}_proxy.mp4"
                local_proxy_path = os.path.join(temp_dir, proxy_filename)
                if browser_can_play_directly(probe_info):
                    logger.info(f"Asset {asset_id} plays as-is in browsers; skipping proxy")
                else:
                    try:
                        logger.info(f"Generating 720p proxy for asset {asset_id}")
                        await run_blocking(FFmpegEngine.generate_proxy, raw_input_path, local_proxy_path, target_height=720)
                        proxy_storage_key = f"projects/{asset.project_id or 'library'}/proxies/{proxy_filename}"
                        await storage.save_local_file(proxy_storage_key, local_proxy_path, content_type="video/mp4")
                    except Exception as proxy_err:
                        logger.warning(f"Proxy generation skipped: {proxy_err}")

                if job:
                    job.progress_percentage = 70
                    await session.commit()

                # Step 4: Extract waveform peaks if audio stream exists
                if probe_info.get("audio_codec"):
                    waveform_filename = f"{asset.id}_waveform.json"
                    local_waveform_path = os.path.join(temp_dir, waveform_filename)
                    try:
                        logger.info(f"Extracting waveform peaks for asset {asset_id}")
                        waveform_data = await run_blocking(FFmpegEngine.extract_waveform_peaks, raw_input_path, local_waveform_path)
                        waveform_storage_key = f"projects/{asset.project_id or 'library'}/waveforms/{waveform_filename}"
                        await storage.save_local_file(waveform_storage_key, local_waveform_path, content_type="application/json")
                    except Exception as wave_err:
                        logger.warning(f"Waveform generation skipped: {wave_err}")
            else:
                # Still images: thumbnail serves as the preview proxy, default 5s duration
                proxy_storage_key = thumb_storage_key or asset.storage_key
                if probe_info.get("duration", 0.0) <= 0.0:
                    probe_info["duration"] = 5.0

            # Update asset record
            asset.duration_seconds = probe_info.get("duration", 5.0 if is_image else 0.0)
            asset.width = probe_info.get("width")
            asset.height = probe_info.get("height")
            asset.fps = probe_info.get("fps") or (25.0 if is_image else None)
            asset.video_codec = probe_info.get("video_codec") or ("image" if is_image else None)
            asset.audio_codec = probe_info.get("audio_codec")
            asset.audio_sample_rate = probe_info.get("audio_sample_rate")
            asset.thumbnail_storage_key = thumb_storage_key
            asset.proxy_storage_key = proxy_storage_key
            asset.waveform_storage_key = waveform_storage_key
            asset.status = "ready"
            asset.error_message = None
            asset.technical_metadata = {
                "probe": probe_info,
                "waveform": waveform_data
            }

            if job:
                job.status = "completed"
                job.progress_percentage = 100
                job.result_data = {
                    "asset_id": asset.id,
                    "duration": probe_info["duration"],
                    "proxy_key": proxy_storage_key,
                    "waveform_key": waveform_storage_key
                }

            await session.commit()
            logger.info(f"Asset ingestion pipeline completed successfully for {asset_id}")

    except Exception as e:
        logger.exception(f"Error during asset ingestion: {e}")
        if asset:
            asset.status = "failed"
            asset.error_message = str(e)
        if job:
            job.status = "failed"
            job.error_message = str(e)
        await session.commit()
    finally:
        if close_session:
            await session.close()


async def run_ingestion_sync(asset_id: str, job_id: str, db=None):
    """Synchronous in-process fallback runner."""
    await run_ingestion_logic(asset_id, job_id, session=db)


@celery_app.task(name="apps.worker.src.tasks.ingest.process_asset_pipeline", bind=True)
def process_asset_pipeline(self, asset_id: str, job_id: str):
    """Celery background worker entrypoint."""
    return asyncio.run(run_ingestion_logic(asset_id, job_id))
