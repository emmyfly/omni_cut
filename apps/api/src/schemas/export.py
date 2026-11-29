from typing import Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class SubmitRenderJobRequest(BaseModel):
    project_id: str
    timeline_id: Optional[str] = None
    preset: Optional[str] = "fast"
    crf: Optional[int] = Field(22, ge=0, le=51)
    audio_bitrate: Optional[str] = "192k"
    fps: Optional[float] = Field(30.0, ge=1.0, le=120.0)
    width: Optional[int] = Field(None, gt=0)
    height: Optional[int] = Field(None, gt=0)
    aspect_ratio: Optional[str] = None  # "16:9", "9:16", "1:1", "4:5"
    enable_denoise: Optional[bool] = False
    selected_caption_track_id: Optional[str] = None
    # Optional hard size limit (MB). When set, the export is encoded to fit it or fails with a reason.
    target_size_mb: Optional[float] = Field(None, gt=0, le=4000)


class SubmitRenderJobResponse(BaseModel):
    # Set when the export will differ from what was asked (e.g. capped at 720p without a worker)
    notice: Optional[str] = None
    job_id: str
    export_id: str
    project_id: str
    status: str
    message: str


class ExportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    timeline_id: str
    storage_key: str
    width: int
    height: int
    duration_seconds: float
    file_size_mb: float
    status: str
    error_message: Optional[str] = None
    download_url: Optional[str] = None
    created_at: datetime

