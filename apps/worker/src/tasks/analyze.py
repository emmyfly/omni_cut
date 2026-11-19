import os
import json
import tempfile
import asyncio
import logging
from typing import Dict, Any, Optional
from sqlalchemy import select

from apps.worker.src.celery_app import celery_app
from apps.api.src.db.session import AsyncSessionLocal, get_db
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.job import Job
from apps.api.src.services.storage_service import get_storage_service
from apps.worker.src.media.scene_detector import SceneDetector
from apps.worker.src.media.silence_detector import SilenceDetector
from apps.worker.src.media.offload import run_blocking
from apps.worker.src.media.transcription_service import TranscriptionService, TranscriptionUnavailable
from apps.worker.src.media.smart_recommender import SmartRecommender

logger = logging.getLogger(__name__)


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


async def run_analysis_logic(
    asset_id: str,
    job_id: str,
    session=None,
    force_reanalyze: bool = False
) -> Dict[str, Any]:
    """
    Executes background content analysis on an asset:
    1. Scene and shot boundary detection with representative keyframes
    2. Silence interval detection
    3. Speech transcription with speaker diarization
    4. Smart editing recommendations
    Caches analysis to avoid redundant computations.
    """
    close_session = False
    gen = None
    if session is None:
        session, gen = await _get_db_session()
        close_session = True

    job = None
    asset = None

    try:
        # Load asset and job
        a_stmt = select(Asset).where(Asset.id == asset_id)
        asset = (await session.execute(a_stmt)).scalar_one_or_none()

        j_stmt = select(Job).where(Job.id == job_id)
        job = (await session.execute(j_stmt)).scalar_one_or_none()

        if not asset:
            raise ValueError(f"Asset {asset_id} not found")

        # Caching check: if already analyzed and not forcing re-analysis, return cached results
        existing_meta = asset.technical_metadata or {}
        if existing_meta.get("analysis_completed") and not force_reanalyze:
            logger.info(f"Reusing cached analysis for asset {asset_id}")
            if job:
                job.status = "completed"
                job.progress_percentage = 100
                job.result_data = {
                    "stage": "Loaded from cache",
                    "scenes_count": len(existing_meta.get("scenes", [])),
                    "silences_count": len(existing_meta.get("silences", [])),
                    "recommendations_count": len(existing_meta.get("recommendations", []))
                }
                await session.commit()
            return existing_meta

        if job:
            job.status = "processing"
            job.progress_percentage = 10
            job.result_data = {**(job.result_data or {}), "stage": "Downloading asset for content analysis"}
            await session.commit()

        storage = get_storage_service()

        with tempfile.TemporaryDirectory() as temp_dir:
            local_media_path = os.path.join(temp_dir, f"asset_{asset.id}_{os.path.basename(asset.file_name)}")
            await storage.download_to_file(asset.storage_key, local_media_path)

            # Step 1: Scene & Shot Boundary Detection (30%)
            if job:
                job.progress_percentage = 25
                job.result_data = {**(job.result_data or {}), "stage": "Detecting scene cuts and keyframe moments"}
                await session.commit()

            scenes = await run_blocking(SceneDetector.detect_scenes, local_media_path, threshold=0.3)
            keyframe_dir = os.path.join(temp_dir, "keyframes")
            await run_blocking(SceneDetector.extract_keyframes, local_media_path, scenes, keyframe_dir)
            await run_blocking(SceneDetector.generate_visual_descriptions, scenes)

            # Upload keyframes to storage
            uploaded_scenes = []
            for s in scenes:
                kf_path = s.get("keyframe_path")
                kf_key = None
                if kf_path and os.path.exists(kf_path):
                    kf_filename = os.path.basename(kf_path)
                    kf_key = f"projects/{asset.project_id or 'library'}/keyframes/{asset.id}_{kf_filename}"
                    await storage.save_local_file(kf_key, kf_path, content_type="image/jpeg")
                s_copy = dict(s)
                s_copy["keyframe_storage_key"] = kf_key
                s_copy.pop("keyframe_path", None)
                uploaded_scenes.append(s_copy)

            # Step 2: Silence Detection (55%)
            if job:
                job.progress_percentage = 50
                job.result_data = {**(job.result_data or {}), "stage": "Analyzing audio cadence and dead air pauses"}
                await session.commit()

            try:
                silences = await run_blocking(
                    SilenceDetector.detect_silence, local_media_path, noise_threshold_db=-32.0, min_silence_duration=0.6
                )
            except Exception as e:
                logger.warning(f"Silence detection skipped: {e}")
                silences = []

            # Step 3: Speech Transcription & Diarization (75%)
            if job:
                job.progress_percentage = 70
                job.result_data = {**(job.result_data or {}), "stage": "Transcribing speech and identifying speakers"}
                await session.commit()

            try:
                transcript = TranscriptionService.transcribe_audio(
                    local_media_path,
                    language="en-NG",
                    enable_diarization=True
                )
            except TranscriptionUnavailable:
                # No speech recognition yet: carry on with the real analysis (scenes, silences) and say so.
                logger.info(f"Speech transcription unavailable; analysing asset {asset_id} without a transcript")
                transcript = None

            if transcript is not None:
                # Save transcript artifact to storage
                transcript_storage_key = f"projects/{asset.project_id or 'library'}/transcripts/transcript_{asset.id}.json"
                transcript_local = os.path.join(temp_dir, f"transcript_{asset.id}.json")
                with open(transcript_local, "w", encoding="utf-8") as f:
                    json.dump(transcript, f, indent=2)
                await storage.save_local_file(transcript_storage_key, transcript_local, content_type="application/json")
                asset.transcript_storage_key = transcript_storage_key

            # Step 4: Smart Editing Recommendations (90%)
            if job:
                job.progress_percentage = 90
                job.result_data = {**(job.result_data or {}), "stage": "Formulating smart editing recommendations"}
                await session.commit()

            recommendations = SmartRecommender.generate_recommendations(
                duration=asset.duration_seconds or (scenes[-1]["end"] if scenes else 0.0),
                silences=silences,
                scenes=uploaded_scenes,
                transcript=transcript or {}
            )

            # Step 5: Persist Analysis Results in Asset Metadata Cache (100%)
            analysis_payload = {
                "analysis_completed": True,
                "scenes": uploaded_scenes,
                "silences": silences,
                "transcript_available": transcript is not None,
                "transcript_summary": {
                    "word_count": transcript.get("word_count", 0),
                    "speakers_count": len(transcript.get("speakers", [])),
                    "language": transcript.get("language", "en-NG"),
                    "full_text": transcript.get("full_text", "")[:300]
                } if transcript is not None else None,
                "recommendations": recommendations
            }

            current_meta = dict(asset.technical_metadata or {})
            current_meta.update(analysis_payload)
            asset.technical_metadata = current_meta

            if job:
                job.status = "completed"
                job.progress_percentage = 100
                job.result_data = {
                    "stage": "Analysis complete",
                    "scenes_count": len(uploaded_scenes),
                    "silences_count": len(silences),
                    "recommendations_count": len(recommendations)
                }

            await session.commit()
            return analysis_payload

    except Exception as e:
        logger.error(f"Media analysis job {job_id} failed for asset {asset_id}: {e}", exc_info=True)
        if job:
            job.status = "failed"
            job.error_message = str(e)[:500]
            if session:
                try:
                    await session.commit()
                except Exception as commit_err:
                    logger.error(f"Could not record the failure of analysis job {job_id}: {commit_err}")
        raise

    finally:
        if close_session and session:
            if gen:
                try:
                    await anext(gen)
                except (StopAsyncIteration, GeneratorExit):
                    pass
            else:
                await session.close()


@celery_app.task(bind=True, name="apps.worker.src.tasks.analyze.analyze_media_task")
def analyze_media_task(self, asset_id: str, job_id: str):
    """
    Celery worker entrypoint for background media content analysis.
    """
    return asyncio.run(run_analysis_logic(asset_id=asset_id, job_id=job_id))

