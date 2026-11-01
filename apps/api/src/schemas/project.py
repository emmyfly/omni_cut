from typing import Optional
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class ProjectCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=1000)
    aspect_ratio: str = Field("16:9", pattern="^(16:9|9:16|1:1|4:5)$")
    target_width: int = Field(1920, gt=0)
    target_height: int = Field(1080, gt=0)
    target_fps: float = Field(30.0, gt=0)


class ProjectUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    aspect_ratio: Optional[str] = None
    active_timeline_id: Optional[str] = None


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    title: str
    description: Optional[str]
    target_width: int
    target_height: int
    target_fps: float
    aspect_ratio: str
    active_timeline_id: Optional[str]
    created_at: datetime
    updated_at: datetime
