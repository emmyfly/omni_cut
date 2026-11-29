import os
import time
import tempfile
import asyncio
import logging
import threading
from typing import Dict, Any, Optional
from sqlalchemy import select

from apps.worker.src.celery_app import celery_app
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine, RenderingCancelledException
from apps.worker.src.media.worker_manager import WorkerConcurrencyManager
from apps.worker.src.media.offload import run_blocking
from apps.api.src.db.session import AsyncSessionLocal, get_db
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.timeline import Timeline
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.job import Job
from apps.api.src.db.models.export import Export
from apps.api.src.services.storage_service import get_storage_service
from packages.timeline_spec.src.timeline_schema import TimelineData

logger = logging.getLogger(__name__)

# How often a running render checks whether the user cancelled it (seconds).
CANCEL_POLL_SECONDS = 2.0


async def _get_db_session():
    """Returns an active DB session, checking for test overrides first."""
    try:
        from apps.api.src.main import app
        if get_db in app.dependency_overrides:
            gen = app.dependency_overrides[get_db]()
            session = await anext(gen)
            return session, gen
    except Exception:
        pass
    return AsyncSessionLocal(), None


async def run_render_logic(
    project_id: str,
    timeline_id: str,
    export_id: str,
    job_id: str,
    export_settings: Optional[Dict[str, Any]] = None,
    session=None
) -> Dict[str, Any]:
    """
    Executes background rendering of a project timeline.
    Monitors progress, handles cancellations, stores final output, and updates job records.
    """
    close_session = False
    gen = None
    if session is None:
        session, gen = await _get_db_session()
        close_session = True

    job = None
    export = None
    timeline_record = None

    export_settings = export_settings or {}
    slot_acquired = False
    cancel_event = threading.Event()  # read by the render thread; set by the watcher below
    progress_lock = asyncio.Lock()    # the AsyncSession is shared by progress writes and the watcher
    watcher = None

    async def stop_watcher():
        nonlocal watcher
        if watcher is not None:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            watcher = None

    try:
        await WorkerConcurrencyManager.acquire_render_slot()
        slot_acquired = True

        # Load records
        j_stmt = select(Job).where(Job.id == job_id)
        job = (await session.execute(j_stmt)).scalar_one_or_none()

        e_stmt = select(Export).where(Export.id == export_id)
        export = (await session.execute(e_stmt)).scalar_one_or_none()

        t_stmt = select(Timeline).where(Timeline.id == timeline_id)
        timeline_record = (await session.execute(t_stmt)).scalar_one_or_none()

        if not timeline_record or not export:
            raise ValueError(f"Timeline {timeline_id} or Export {export_id} not found")

        if job:
            job.status = "processing"
            job.progress_percentage = 5
            job.result_data = {**(job.result_data or {}), "stage": "Preparing assets and media"}
            await session.commit()

        export.status = "rendering"
        await session.commit()

        # Parse timeline specification
        timeline_data = TimelineData.model_validate(timeline_record.tracks_data)

        # Download referenced assets
        storage = get_storage_service()
        a_stmt = select(Asset).where(Asset.project_id == project_id)
        assets = (await session.execute(a_stmt)).scalars().all()
        asset_lookup = {a.id: a for a in assets}

        if job:
            async def watch_for_cancellation():
                # The cancel endpoint only changes the job row. Notice it and tell the render thread.
                while True:
                    await asyncio.sleep(CANCEL_POLL_SECONDS)
                    async with progress_lock:
                        try:
                            await session.refresh(job)
                        except Exception as ex:
                            logger.debug(f"Cancellation check skipped: {ex}")
                            continue
                        if job.status == "cancelled":
                            cancel_event.set()
                            return

            watcher = asyncio.create_task(watch_for_cancellation())

        with tempfile.TemporaryDirectory() as temp_dir:
            asset_file_map: Dict[str, str] = {}
            for track in timeline_data.tracks:
                for clip in track.clips:
                    if clip.asset_id not in asset_file_map:
                        asset = asset_lookup.get(clip.asset_id)
                        if not asset:
                            raise ValueError(f"Asset '{clip.asset_id}' not found in project assets")
                        local_path = os.path.join(temp_dir, f"asset_{asset.id}_{os.path.basename(asset.file_name or 'media.mp4')}")
                        await storage.download_to_file(asset.storage_key, local_path)
                        asset_file_map[asset.id] = local_path
                        if cancel_event.is_set():
                            raise RenderingCancelledException("Rendering cancelled while preparing assets.")

            if cancel_event.is_set():
                raise RenderingCancelledException("Rendering cancelled before encoding started.")

            if job:
                job.progress_percentage = 15
                job.result_data = {**(job.result_data or {}), "stage": "Compiling timeline and filters"}
                async with progress_lock:
                    await session.commit()

            rendered_output_path = os.path.join(temp_dir, f"output_{export_id}.mp4")

            # Progress reporting. The render runs on a worker thread and calls on_progress from there; the
            # database session belongs to the event loop, so each update is handed to the loop and written
            # one at a time (an AsyncSession cannot run two commits at once).
            loop = asyncio.get_running_loop()
            pending_updates: list = []
            last_persisted = [time.time()]
            last_pct = [15]

            async def persist_progress(pct: int, stage_desc: str):
                if not job:
                    return
                async with progress_lock:
                    job.progress_percentage = pct
                    job.result_data = {**(job.result_data or {}), "stage": stage_desc}
                    try:
                        await session.commit()
                    except Exception as ex:
                        logger.warning(f"Could not persist render progress: {ex}")

            def on_progress(pct: int, stage_desc: str):  # runs on the render thread
                now = time.time()
                if job and (pct - last_pct[0] >= 5 or now - last_persisted[0] > 1.5):
                    last_persisted[0] = now
                    last_pct[0] = pct
                    pending_updates.append(asyncio.run_coroutine_threadsafe(persist_progress(pct, stage_desc), loop))

            # Execute rendering off the event loop
            try:
                out_info = await run_blocking(
                    FFmpegRenderEngine.render_timeline,
                    timeline=timeline_data,
                    asset_file_map=asset_file_map,
                    output_file_path=rendered_output_path,
                    target_preset=export_settings.get("preset", "fast"),
                    target_crf=int(export_settings.get("crf", 22)),
                    target_audio_bitrate=str(export_settings.get("audio_bitrate", "192k")),
                    target_fps=float(export_settings["fps"]) if export_settings.get("fps") else None,
                    target_width=int(export_settings["width"]) if export_settings.get("width") else None,
                    target_height=int(export_settings["height"]) if export_settings.get("height") else None,
                    enable_denoise=bool(export_settings.get("enable_denoise", False)),
                    selected_caption_track_id=export_settings.get("selected_caption_track_id"),
                    target_size_bytes=(int(float(export_settings["target_size_mb"]) * 1_000_000)
                                       if export_settings.get("target_size_mb") else None),
                    low_resource=bool(export_settings.get("low_resource", False)),
                    progress_callback=on_progress,
                    is_cancelled=cancel_event.is_set,
                )
            finally:
                # Let in-flight progress writes finish before this task touches the session again.
                if pending_updates:
                    await asyncio.gather(*(asyncio.wrap_future(f) for f in pending_updates), return_exceptions=True)

            if cancel_event.is_set():
                raise RenderingCancelledException("Rendering cancelled before upload.")

            # Upload rendered file to persistent storage
            export_storage_key = export.storage_key or f"projects/{project_id}/exports/export_{export_id}.mp4"
            await storage.save_local_file(export_storage_key, rendered_output_path, content_type="video/mp4")

            file_size_mb = round(os.path.getsize(rendered_output_path) / (1024 * 1024), 2)
            download_url = await storage.get_download_url(export_storage_key)

            # A cancel that arrived during the upload must not be overwritten by "completed".
            await stop_watcher()
            if job:
                await session.refresh(job)
                if job.status == "cancelled":
                    raise RenderingCancelledException("Rendering cancelled before completion.")

            export.width = out_info.get("width", timeline_data.canvas.width)
            export.height = out_info.get("height", timeline_data.canvas.height)
            export.duration_seconds = out_info.get("duration", timeline_data.duration_seconds)
            export.file_size_mb = file_size_mb
            export.status = "ready"

            if job:
                job.status = "completed"
                job.progress_percentage = 100
                job.result_data = {
                    "export_id": export_id,
                    "download_url": download_url,
                    "file_size_mb": file_size_mb,
                    "duration_seconds": export.duration_seconds,
                    "width": export.width,
                    "height": export.height
                }

            await session.commit()
            return job.result_data if job else {}

    except RenderingCancelledException as cancel_err:
        await stop_watcher()
        logger.info(f"Render job {job_id} cancelled.")
        if export:
            export.status = "cancelled"
            export.error_message = "Cancelled by user"
        if job:
            job.status = "cancelled"
            job.error_message = "Rendering cancelled by user"
        if session:
            try:
                await session.commit()
            except Exception as commit_err:
                logger.error(f"Could not record the cancellation of render job {job_id}: {commit_err}")
        return {"status": "cancelled", "job_id": job_id}

    except Exception as e:
        await stop_watcher()
        logger.error(f"Render job {job_id} failed: {e}", exc_info=True)
        if export:
            export.status = "failed"
            export.error_message = str(e)[:500]
        if job:
            job.status = "failed"
            job.error_message = str(e)[:500]
        if session:
            try:
                await session.commit()
            except Exception as commit_err:
                logger.error(f"Could not record the failure of render job {job_id}: {commit_err}")
        raise

    finally:
        await stop_watcher()
        if slot_acquired:
            WorkerConcurrencyManager.release_render_slot()

        if close_session and session:
            if gen:
                try:
                    await anext(gen)
                except (StopAsyncIteration, GeneratorExit):
                    pass
            else:
                await session.close()


@celery_app.task(bind=True, name="apps.worker.src.tasks.render.render_timeline_task")
def render_timeline_task(
    self,
    project_id: str,
    timeline_id: str,
    export_id: str,
    job_id: str,
    export_settings: Optional[Dict[str, Any]] = None
):
    """
    Celery entrypoint for background video rendering.
    """
    return asyncio.run(
        run_render_logic(
            project_id=project_id,
            timeline_id=timeline_id,
            export_id=export_id,
            job_id=job_id,
            export_settings=export_settings
        )
    )
