import os
import uuid
import re
import tempfile
import logging
from typing import List, Optional
from fastapi import (
    APIRouter, Depends, HTTPException, status, UploadFile, File, Form, Query, Request, Response, BackgroundTasks
)
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.job import Job
from apps.api.src.schemas.asset import (
    AssetInitUploadRequest,
    AssetInitUploadResponse,
    AssetResponse,
    ChunkUploadResponse,
    DeleteAssetResponse
)
from apps.api.src.core.config import settings
from apps.api.src.services.storage_service import get_storage_service, LocalStorageService
from apps.api.src.core.security import get_current_user, get_optional_user, get_current_user_media, get_optional_user_media, guest_mode_allowed, get_or_create_guest_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/assets", tags=["Assets & Media Ingestion"])


async def resolve_effective_user(
    current_user: Optional[User],
    db: AsyncSession
) -> User:
    """Authenticated user, or the shared guest only where guest mode is permitted."""
    if current_user:
        return current_user
    if not guest_mode_allowed():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await get_or_create_guest_user(db)


# Temporary chunk directory for resumable uploads
CHUNK_TEMP_DIR = os.path.join(tempfile.gettempdir(), "omnicut_chunk_uploads")
os.makedirs(CHUNK_TEMP_DIR, exist_ok=True)


def sanitize_filename(name: str) -> str:
    base_name = os.path.basename(name)
    sanitized = re.sub(r"[^a-zA-Z0-9_.-]", "_", base_name)
    return sanitized or "video.mp4"


def validate_video_file_spec(file_name: str, mime_type: str, file_size_bytes: int):
    # 1. Check size bounds
    if file_size_bytes <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File size must be greater than 0 bytes")
    if file_size_bytes > settings.MAX_UPLOAD_SIZE_BYTES:
        max_mb = settings.MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds maximum upload size of {max_mb} MB"
        )

    # 2. Check extension
    ext = os.path.splitext(file_name)[1].lower()
    if ext not in settings.ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file extension '{ext}'. Allowed: {', '.join(settings.ALLOWED_VIDEO_EXTENSIONS)}"
        )

    # 3. Check MIME type (allow video/*, image/*, and configured types)
    if not (mime_type.startswith("video/") or mime_type.startswith("image/") or mime_type in settings.ALLOWED_VIDEO_MIME_TYPES):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported MIME type '{mime_type}'. Must be a video or image format."
        )


def validate_media_magic_bytes(header_bytes: bytes) -> bool:
    """Verifies that the initial bytes match known video, audio, or image container signatures."""
    if len(header_bytes) < 3:
        return False
    # PNG: \x89PNG
    if header_bytes[:4] == b"\x89PNG":
        return True
    # JPEG: \xff\xd8\xff
    if header_bytes[:3] == b"\xff\xd8\xff":
        return True
    # GIF: GIF87a or GIF89a
    if header_bytes[:3] == b"GIF":
        return True
    # WebP: RIFF...WEBP
    if len(header_bytes) >= 12 and header_bytes[:4] == b"RIFF" and header_bytes[8:12] == b"WEBP":
        return True
    # MP4 / QuickTime: 'ftyp' or 'moov' in first 32 bytes
    if b"ftyp" in header_bytes[:32] or b"moov" in header_bytes[:32]:
        return True
    # EBML (Matroska / WebM)
    if len(header_bytes) >= 4 and header_bytes[:4] == b"\x1a\x45\xdf\xa3":
        return True
    # RIFF (AVI / WAV)
    if len(header_bytes) >= 4 and header_bytes[:4] == b"RIFF":
        return True
    # MPEG / MP3 sync or ID3
    if header_bytes[:3] == b"ID3" or (len(header_bytes) >= 2 and header_bytes[0] == 0xFF and (header_bytes[1] & 0xE0) == 0xE0):
        return True
    # FLAC
    if len(header_bytes) >= 4 and header_bytes[:4] == b"fLaC":
        return True
    # OGG
    if len(header_bytes) >= 4 and header_bytes[:4] == b"OggS":
        return True
    return False


async def enrich_asset_response(asset: Asset, storage) -> AssetResponse:
    thumbnail_url = None
    proxy_url = None
    waveform_url = None

    if asset.thumbnail_storage_key:
        thumbnail_url = await storage.get_download_url(asset.thumbnail_storage_key)
    if asset.proxy_storage_key:
        proxy_url = await storage.get_download_url(asset.proxy_storage_key)
    elif asset.storage_key:
        proxy_url = await storage.get_download_url(asset.storage_key)
    if asset.waveform_storage_key:
        waveform_url = await storage.get_download_url(asset.waveform_storage_key)

    waveform_data = None
    if asset.technical_metadata and "waveform" in asset.technical_metadata:
        waveform_data = asset.technical_metadata["waveform"]

    return AssetResponse(
        id=asset.id,
        user_id=asset.user_id,
        project_id=asset.project_id,
        file_name=asset.file_name,
        mime_type=asset.mime_type,
        file_size_bytes=asset.file_size_bytes,
        duration_seconds=asset.duration_seconds,
        width=asset.width,
        height=asset.height,
        fps=asset.fps,
        video_codec=asset.video_codec,
        audio_codec=asset.audio_codec,
        status=asset.status,
        error_message=asset.error_message,
        thumbnail_url=thumbnail_url,
        proxy_url=proxy_url,
        waveform_url=waveform_url,
        waveform_data=waveform_data,
        created_at=asset.created_at
    )


async def dispatch_ingestion(asset: Asset, job: Job, db: AsyncSession) -> None:
    """
    Runs media ingestion (probe, thumbnail, proxy, waveform).

    With ENABLE_CELERY the work is queued for a worker and the request returns while the
    asset is still "processing" (clients poll the asset until it is ready or failed).
    If queueing is disabled, no worker is listening on the ingest queue, or the broker is
    unreachable, ingestion runs in-process so uploads keep working, at the cost of holding
    the request open.
    """
    from apps.worker.src.tasks.ingest import process_asset_pipeline, run_ingestion_sync
    from apps.api.src.services.job_recovery import mark_runner, RUNNER_INLINE, RUNNER_CELERY

    from apps.api.src.services.worker_presence import worker_available
    from apps.worker.src.config import worker_settings

    if settings.ENABLE_CELERY and await worker_available(worker_settings.QUEUE_INGEST):
        try:
            process_asset_pipeline.apply_async(
                args=[asset.id, job.id],
                retry=True,
                retry_policy={"max_retries": 1, "interval_start": 0, "interval_step": 0.2, "interval_max": 0.5},
            )
            job.status = "queued"
            job.progress_percentage = 0
            mark_runner(job, RUNNER_CELERY)
            await db.commit()
            return
        except Exception as ex:
            logger.warning(f"Could not queue ingestion for asset {asset.id}; running in-process: {ex}")

    # Runs inside this process: record that, so a restart that kills it can be detected.
    mark_runner(job, RUNNER_INLINE)
    await db.commit()
    await run_ingestion_sync(asset.id, job.id, db)


# ── Upload Endpoints ──────────────────────────────────────────

@router.post("/init-upload", response_model=AssetInitUploadResponse)
async def init_upload(
    payload: AssetInitUploadRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Validates media specifications, verifies ownership, and returns pre-signed/direct upload instructions.
    """
    effective_user = await resolve_effective_user(current_user, db)
    validate_video_file_spec(payload.file_name, payload.mime_type, payload.file_size_bytes)

    # Verify project if provided
    if payload.project_id and payload.project_id.strip():
        if payload.project_id.strip() == "library":
            project_id = None
        else:
            stmt = select(Project).where(
                Project.id == payload.project_id.strip(),
                Project.user_id == effective_user.id
            )
            result = await db.execute(stmt)
            project = result.scalar_one_or_none()
            if not project:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found or unauthorized")
            project_id = project.id
    else:
        project_id = None

    asset_id = str(uuid.uuid4())
    safe_name = sanitize_filename(payload.file_name)
    folder = f"projects/{project_id}/raw" if project_id else f"users/{effective_user.id}/raw"
    storage_key = f"{folder}/{asset_id}_{safe_name}"

    storage = get_storage_service()
    upload_info = await storage.generate_upload_url(
        key=storage_key,
        content_type=payload.mime_type
    )

    asset = Asset(
        id=asset_id,
        user_id=effective_user.id,
        project_id=project_id,
        storage_key=storage_key,
        file_name=payload.file_name,
        mime_type=payload.mime_type,
        file_size_bytes=payload.file_size_bytes,
        status="pending_upload"
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)

    return AssetInitUploadResponse(
        asset_id=asset.id,
        upload_url=upload_info["upload_url"],
        method=upload_info.get("method", "POST"),
        storage_key=storage_key
    )


STREAM_CHUNK_BYTES = 1024 * 1024  # 1MB read buffer
MAX_CHUNK_REQUEST_BYTES = 32 * 1024 * 1024  # upper bound for a single resumable-upload chunk


async def _stream_upload_to_path(file: UploadFile, dest_path: str) -> tuple[int, bool]:
    """
    Streams an upload to disk without holding it in memory.
    Returns (bytes_written, header_is_valid). Stops early on an invalid container header,
    and raises HTTP 413 (removing the partial file) once MAX_UPLOAD_SIZE_BYTES is exceeded.
    """
    total = 0
    first_chunk = True
    try:
        with open(dest_path, "wb") as buffer:
            while chunk := await file.read(STREAM_CHUNK_BYTES):
                if first_chunk:
                    first_chunk = False
                    if not validate_media_magic_bytes(chunk):
                        return total, False
                total += len(chunk)
                if total > settings.MAX_UPLOAD_SIZE_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"File exceeds the {settings.MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)}MB upload limit."
                    )
                buffer.write(chunk)
    except BaseException:
        _remove_quietly(dest_path)
        raise
    return total, True


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


async def _process_direct_upload(asset: Asset, file: UploadFile, db: AsyncSession) -> AssetResponse:
    storage = get_storage_service()
    invalid_format = False

    if isinstance(storage, LocalStorageService):
        dest_path = storage._get_abs_path(asset.storage_key)
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        total_bytes, header_ok = await _stream_upload_to_path(file, dest_path)
        invalid_format = not header_ok
        if invalid_format:
            _remove_quietly(dest_path)
    else:
        # Stage on local disk (never in RAM), then hand the file to object storage.
        staging_path = os.path.join(CHUNK_TEMP_DIR, f"direct_{asset.id}")
        try:
            total_bytes, header_ok = await _stream_upload_to_path(file, staging_path)
            invalid_format = not header_ok
            if not invalid_format:
                await storage.save_local_file(asset.storage_key, staging_path, content_type=file.content_type)
        finally:
            _remove_quietly(staging_path)

    asset.file_size_bytes = total_bytes

    if invalid_format:
        asset.status = "failed"
        asset.error_message = "Invalid media file: header does not match supported video or audio container formats."
        await db.commit()
        await db.refresh(asset)
        return await enrich_asset_response(asset, storage)

    asset.status = "processing"
    await db.commit()

    # Trigger ingestion
    job = Job(
        project_id=asset.project_id,
        task_type="INGEST",
        status="processing",
        progress_percentage=10,
        result_data={"asset_id": asset.id}
    )
    db.add(job)
    await db.commit()

    await dispatch_ingestion(asset, job, db)
    await db.refresh(asset)

    return await enrich_asset_response(asset, storage)


@router.post("/upload-direct/{asset_id}", response_model=AssetResponse)
async def upload_direct_stream(
    asset_id: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Direct streaming upload for single-file ingestion without buffering entire file in memory.
    """
    effective_user = await resolve_effective_user(current_user, db)
    stmt = select(Asset).where(Asset.id == asset_id, Asset.user_id == effective_user.id)
    res = await db.execute(stmt)
    asset = res.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found or unauthorized")

    return await _process_direct_upload(asset, file, db)


@router.post("/upload-direct", response_model=AssetResponse)
async def upload_direct_by_key(
    key: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Direct streaming upload by storage key for backward compatibility.
    """
    effective_user = await resolve_effective_user(current_user, db)
    stmt = select(Asset).where(Asset.storage_key == key, Asset.user_id == effective_user.id)
    res = await db.execute(stmt)
    asset = res.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found or unauthorized")

    return await _process_direct_upload(asset, file, db)


@router.post("/upload-chunk/{asset_id}", response_model=ChunkUploadResponse)
async def upload_chunk(
    asset_id: str,
    chunk_index: int = Form(...),
    total_chunks: int = Form(...),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Resumable chunked upload endpoint. Stitches chunks on disk without overloading application memory.
    """
    effective_user = await resolve_effective_user(current_user, db)
    stmt = select(Asset).where(Asset.id == asset_id, Asset.user_id == effective_user.id)
    res = await db.execute(stmt)
    asset = res.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found or unauthorized")

    temp_assembly_path = os.path.join(CHUNK_TEMP_DIR, f"assembly_{asset.id}")
    chunk_bytes = await file.read(MAX_CHUNK_REQUEST_BYTES + 1)
    if len(chunk_bytes) > MAX_CHUNK_REQUEST_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Chunk exceeds the {MAX_CHUNK_REQUEST_BYTES // (1024 * 1024)}MB per-request limit."
        )

    # Validate container signature on initial chunk
    if chunk_index == 0 and not validate_media_magic_bytes(chunk_bytes):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid media file: header does not match supported video or audio container formats."
        )

    # Append chunk
    mode = "wb" if chunk_index == 0 else "ab"
    with open(temp_assembly_path, mode) as f:
        f.write(chunk_bytes)

    if os.path.getsize(temp_assembly_path) > settings.MAX_UPLOAD_SIZE_BYTES:
        _remove_quietly(temp_assembly_path)
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds the {settings.MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)}MB upload limit."
        )

    is_complete = (chunk_index >= total_chunks - 1)

    if is_complete:
        total_size = os.path.getsize(temp_assembly_path)
        asset.file_size_bytes = total_size
        asset.status = "processing"

        # Save assembled file to final storage key
        storage = get_storage_service()
        await storage.save_local_file(asset.storage_key, temp_assembly_path, content_type=asset.mime_type)

        # Cleanup temp assembly
        try:
            os.remove(temp_assembly_path)
        except OSError:
            pass

        # Trigger ingestion
        job = Job(
            project_id=asset.project_id,
            task_type="INGEST",
            status="processing",
            progress_percentage=10,
            result_data={"asset_id": asset.id}
        )
        db.add(job)
        await db.commit()

        await dispatch_ingestion(asset, job, db)
        await db.refresh(asset)

    return ChunkUploadResponse(
        asset_id=asset.id,
        chunk_index=chunk_index,
        total_chunks=total_chunks,
        is_complete=is_complete,
        bytes_received=len(chunk_bytes)
    )


@router.post("/{asset_id}/complete-upload", response_model=AssetResponse)
async def complete_upload(
    asset_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Validates completed upload in storage and triggers background media ingestion.
    """
    effective_user = await resolve_effective_user(current_user, db)
    stmt = select(Asset).where(Asset.id == asset_id, Asset.user_id == effective_user.id)
    result = await db.execute(stmt)
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found or unauthorized")

    storage = get_storage_service()
    exists = await storage.file_exists(asset.storage_key)
    if not exists:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, 
            detail="File has not been uploaded to the specified storage location."
        )

    asset.status = "processing"
    job = Job(
        project_id=asset.project_id,
        task_type="INGEST",
        status="queued",
        progress_percentage=0,
        result_data={"asset_id": asset.id}
    )
    db.add(job)
    await db.commit()
    await db.refresh(asset)

    await dispatch_ingestion(asset, job, db)
    await db.refresh(asset)

    return await enrich_asset_response(asset, storage)


# ── Media Retrieval & Management Endpoints ───────────────────

@router.get("/library", response_model=List[AssetResponse])
async def list_user_media_library(
    search: Optional[str] = Query(None, description="Filter by filename"),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Retrieves all uploaded media assets belonging to the authenticated user.
    """
    effective_user = await resolve_effective_user(current_user, db)
    query = select(Asset).where(Asset.user_id == effective_user.id)
    if search:
        query = query.where(Asset.file_name.ilike(f"%{search}%"))
    query = query.order_by(desc(Asset.created_at))

    result = await db.execute(query)
    assets = result.scalars().all()
    storage = get_storage_service()
    return [await enrich_asset_response(asset, storage) for asset in assets]


@router.get("/by-project/{project_id}", response_model=List[AssetResponse])
async def list_project_assets(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Retrieves assets attached to a specific project owned by the user.
    """
    effective_user = await resolve_effective_user(current_user, db)
    stmt = (
        select(Asset)
        .where(Asset.project_id == project_id, Asset.user_id == effective_user.id)
        .order_by(desc(Asset.created_at))
    )
    result = await db.execute(stmt)
    assets = result.scalars().all()
    storage = get_storage_service()
    return [await enrich_asset_response(asset, storage) for asset in assets]


@router.get("/{asset_id}", response_model=AssetResponse)
async def get_asset(
    asset_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Retrieves detailed media metadata for an individual asset.
    """
    effective_user = await resolve_effective_user(current_user, db)
    stmt = select(Asset).where(Asset.id == asset_id, Asset.user_id == effective_user.id)
    result = await db.execute(stmt)
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found or unauthorized")
    
    storage = get_storage_service()
    return await enrich_asset_response(asset, storage)


@router.get("/{asset_id}/upload-status")
async def get_upload_status(
    asset_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Returns progress and chunk recovery state for an in-flight or interrupted upload.
    Assists client recovery after mobile data or Wi-Fi interruptions.
    """
    effective_user = await resolve_effective_user(current_user, db)
    stmt = select(Asset).where(Asset.id == asset_id, Asset.user_id == effective_user.id)
    res = await db.execute(stmt)
    asset = res.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")

    temp_assembly_path = os.path.join(CHUNK_TEMP_DIR, f"assembly_{asset.id}")
    bytes_assembled = 0
    if os.path.exists(temp_assembly_path):
        bytes_assembled = os.path.getsize(temp_assembly_path)
    elif asset.status in ["ready", "processing"]:
        bytes_assembled = asset.file_size_bytes

    progress_pct = 0.0
    if asset.file_size_bytes > 0:
        progress_pct = min(100.0, round((bytes_assembled / asset.file_size_bytes) * 100, 1))

    return {
        "asset_id": asset.id,
        "status": asset.status,
        "file_name": asset.file_name,
        "expected_bytes": asset.file_size_bytes,
        "bytes_received": bytes_assembled,
        "progress_percentage": progress_pct,
        "resumable": asset.status == "pending_upload",
        "error_message": asset.error_message
    }


@router.get("/{asset_id}/preview")
async def preview_media_asset(
    asset_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user_media)
):
    """
    Secure video preview endpoint with HTTP 206 partial content range streaming.
    Only accessible by the media owner.
    """
    effective_user = await resolve_effective_user(current_user, db)
    stmt = select(Asset).where(Asset.id == asset_id, Asset.user_id == effective_user.id)
    result = await db.execute(stmt)
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found or unauthorized")

    storage = get_storage_service()
    # Prefer lightweight 720p proxy if ready
    target_key = asset.proxy_storage_key or asset.storage_key
    if not target_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No media preview file available")

    if isinstance(storage, LocalStorageService):
        file_path = storage._get_abs_path(target_key)
        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail="Preview media file not found on disk")
        
        file_size = os.path.getsize(file_path)
        range_header = request.headers.get("range")

        if range_header:
            range_match = re.search(r"bytes=(\d+)-(\d*)", range_header)
            if range_match:
                start = int(range_match.group(1))
                end = int(range_match.group(2)) if range_match.group(2) else file_size - 1
                length = end - start + 1

                def iter_file():
                    with open(file_path, "rb") as f:
                        f.seek(start)
                        bytes_read = 0
                        chunk_size = 1024 * 1024
                        while bytes_read < length:
                            read_len = min(chunk_size, length - bytes_read)
                            data = f.read(read_len)
                            if not data:
                                break
                            bytes_read += len(data)
                            yield data

                headers = {
                    "Content-Range": f"bytes {start}-{end}/{file_size}",
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(length),
                    "Content-Type": asset.mime_type or "video/mp4",
                }
                return StreamingResponse(iter_file(), status_code=206, headers=headers)

        def full_iter():
            with open(file_path, "rb") as f:
                while chunk := f.read(1024 * 1024):
                    yield chunk

        return StreamingResponse(
            full_iter(), 
            status_code=200, 
            headers={"Content-Length": str(file_size), "Accept-Ranges": "bytes", "Content-Type": asset.mime_type or "video/mp4"}
        )
    else:
        url = await storage.get_download_url(target_key)
        return Response(status_code=307, headers={"Location": url})


@router.delete("/{asset_id}", response_model=DeleteAssetResponse)
async def delete_asset(
    asset_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Permanently deletes a media asset and all associated proxies, waveforms, and thumbnails.
    Enforces strict ownership authorization.
    """
    effective_user = await resolve_effective_user(current_user, db)
    stmt = select(Asset).where(Asset.id == asset_id, Asset.user_id == effective_user.id)
    result = await db.execute(stmt)
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found or unauthorized")

    storage = get_storage_service()

    # Clean up storage artifacts
    artifacts = [
        asset.storage_key,
        asset.proxy_storage_key,
        asset.thumbnail_storage_key,
        asset.waveform_storage_key,
    ]
    for key in artifacts:
        if key:
            await storage.delete_file(key)

    await db.delete(asset)
    await db.commit()

    return DeleteAssetResponse(
        asset_id=asset_id,
        status="deleted",
        message="Media asset and all associated proxies successfully deleted."
    )


# Backward compatibility for direct range stream by key with ownership verification
@router.get("/stream")
async def stream_media(
    key: str = Query(...), 
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user_media)
):
    storage = get_storage_service()

    # Enforce object authorization: check if key belongs to user's Asset or Export
    from apps.api.src.db.models.export import Export
    a_stmt = select(Asset).where(
        (Asset.storage_key == key) | 
        (Asset.proxy_storage_key == key) | 
        (Asset.thumbnail_storage_key == key),
        Asset.user_id == current_user.id
    )
    a_res = await db.execute(a_stmt)
    asset_match = a_res.scalar_one_or_none()

    if not asset_match:
        e_stmt = (
            select(Export)
            .join(Project, Export.project_id == Project.id)
            .where(Export.storage_key == key, Project.user_id == current_user.id)
        )
        e_res = await db.execute(e_stmt)
        export_match = e_res.scalar_one_or_none()
        if not export_match:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized access to requested media key")

    if isinstance(storage, LocalStorageService):
        try:
            file_path = storage._get_abs_path(key)
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail="File not found")
        file_size = os.path.getsize(file_path)
        range_header = request.headers.get("range") if request else None

        if range_header:
            range_match = re.search(r"bytes=(\d+)-(\d*)", range_header)
            if range_match:
                start = int(range_match.group(1))
                end = int(range_match.group(2)) if range_match.group(2) else file_size - 1
                length = end - start + 1

                def iter_file():
                    with open(file_path, "rb") as f:
                        f.seek(start)
                        bytes_read = 0
                        chunk_size = 1024 * 1024
                        while bytes_read < length:
                            read_len = min(chunk_size, length - bytes_read)
                            data = f.read(read_len)
                            if not data:
                                break
                            bytes_read += len(data)
                            yield data

                headers = {
                    "Content-Range": f"bytes {start}-{end}/{file_size}",
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(length),
                    "Content-Type": "video/mp4",
                }
                return StreamingResponse(iter_file(), status_code=206, headers=headers)

        def full_iter():
            with open(file_path, "rb") as f:
                while chunk := f.read(1024 * 1024):
                    yield chunk

        return StreamingResponse(
            full_iter(), 
            status_code=200, 
            headers={"Content-Length": str(file_size), "Accept-Ranges": "bytes", "Content-Type": "video/mp4"}
        )
    else:
        url = await storage.get_download_url(key)
        return Response(status_code=307, headers={"Location": url})


# ── Advanced AI Video Content Understanding & Intelligence (Phase 10) ──

@router.post("/{asset_id}/analyze")
async def analyze_asset(
    asset_id: str,
    background_tasks: BackgroundTasks,
    force_reanalyze: bool = Query(False),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Initiates AI video content understanding, scene detection, silence excision analysis,
    speech transcription, and smart editing recommendations.
    Caches analysis to avoid redundant re-processing.
    """
    stmt = select(Asset).where(Asset.id == asset_id, Asset.user_id == current_user.id)
    res = await db.execute(stmt)
    asset = res.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found or unauthorized")

    # Check cache first
    existing_meta = asset.technical_metadata or {}
    if existing_meta.get("analysis_completed") and not force_reanalyze:
        return {
            "status": "completed",
            "cached": True,
            "message": "Analysis loaded from cache",
            "data": existing_meta
        }

    job_id = str(uuid.uuid4())
    job = Job(
        id=job_id,
        project_id=asset.project_id,
        task_type="ANALYZE",
        status="queued",
        progress_percentage=0,
        result_data={"stage": "Queued for content intelligence analysis"}
    )
    db.add(job)
    await db.commit()

    from apps.worker.src.tasks.analyze import analyze_media_task, run_analysis_logic

    # Dispatch to Celery worker with graceful BackgroundTasks fallback
    from apps.api.src.services.job_recovery import mark_runner, RUNNER_INLINE, RUNNER_CELERY
    from apps.api.src.services.worker_presence import worker_available
    from apps.worker.src.config import worker_settings
    try:
        if not await worker_available(worker_settings.QUEUE_ANALYZE):
            raise RuntimeError("no worker is consuming the analysis queue")
        analyze_media_task.delay(asset_id=asset.id, job_id=job_id)
        mark_runner(job, RUNNER_CELERY)
    except Exception as ex:
        logger.warning(f"Task broker unavailable ({type(ex).__name__}); running analysis inside the API")
        mark_runner(job, RUNNER_INLINE)
        background_tasks.add_task(
            run_analysis_logic,
            asset_id=asset.id,
            job_id=job_id,
            force_reanalyze=force_reanalyze
        )
    await db.commit()

    return {
        "status": "queued",
        "cached": False,
        "job_id": job_id,
        "asset_id": asset.id,
        "message": "Media analysis job successfully queued"
    }


@router.get("/{asset_id}/analysis")
async def get_asset_analysis(
    asset_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Retrieves cached media content understanding, scenes, silence ranges,
    visual descriptions, and speaker-attributed transcript for an asset.
    """
    stmt = select(Asset).where(Asset.id == asset_id, Asset.user_id == current_user.id)
    res = await db.execute(stmt)
    asset = res.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found or unauthorized")

    meta = asset.technical_metadata or {}
    if not meta.get("analysis_completed"):
        return {
            "analysis_completed": False,
            "asset_id": asset_id,
            "message": "Analysis not yet run for this asset. Post to /{asset_id}/analyze to initiate."
        }

    return {
        "analysis_completed": True,
        "asset_id": asset_id,
        "scenes": meta.get("scenes", []),
        "silences": meta.get("silences", []),
        "transcript_summary": meta.get("transcript_summary", {}),
        "recommendations": meta.get("recommendations", [])
    }
