from typing import Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class AssetInitUploadRequest(BaseModel):
    project_id: Optional[str] = ""
    file_name: str
    file_size_bytes: int = Field(..., gt=0)
    mime_type: str


class AssetInitUploadResponse(BaseModel):
    asset_id: str
    upload_url: str
    method: str
    storage_key: str


class AssetCompleteUploadRequest(BaseModel):
    asset_id: str


class AssetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: Optional[str] = None
    project_id: Optional[str] = None
    file_name: str
    mime_type: str
    file_size_bytes: int
    duration_seconds: float
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    status: str
    error_message: Optional[str] = None
    thumbnail_url: Optional[str] = None
    proxy_url: Optional[str] = None
    waveform_url: Optional[str] = None
    waveform_data: Optional[Dict[str, Any]] = None
    created_at: datetime


class ChunkUploadResponse(BaseModel):
    asset_id: str
    chunk_index: int
    total_chunks: int
    is_complete: bool
    bytes_received: int


class DeleteAssetResponse(BaseModel):
    asset_id: str
    status: str
    message: str
