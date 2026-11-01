from typing import Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, ConfigDict
from packages.timeline_spec.src.timeline_schema import TimelineData


class TimelineUpdateRequest(BaseModel):
    tracks_data: TimelineData
    change_summary: Optional[str] = "Manual user update"
    expected_version: Optional[int] = None


class TimelineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    version: int
    duration_seconds: float
    tracks_data: Dict[str, Any]
    change_summary: str
    created_at: datetime


class TrimClipRequest(BaseModel):
    clip_id: str
    source_in: float
    source_out: float
    timeline_in: Optional[float] = None
    timeline_out: Optional[float] = None


class MuteRequest(BaseModel):
    track_id: Optional[str] = None
    clip_id: Optional[str] = None
    muted: Optional[bool] = None
    volume: Optional[float] = None


class CanvasUpdateRequest(BaseModel):
    aspect_ratio: str
    width: Optional[int] = None
    height: Optional[int] = None
