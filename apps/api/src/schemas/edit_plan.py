from datetime import datetime
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, ConfigDict, Field
from apps.api.src.schemas.timeline import TimelineResponse


class GeneratePlanRequest(BaseModel):
    project_id: str
    user_prompt: str = Field(..., min_length=2, max_length=2000)
    parent_plan_id: Optional[str] = None


class EditPlanActionResponse(BaseModel):
    action_type: str
    description: str
    parameters: Dict[str, Any] = Field(default_factory=dict)


class EditPlanResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    user_prompt: str
    summary: str
    status: str
    actions: List[EditPlanActionResponse] = Field(default_factory=list)
    estimated_duration_delta: float = 0.0
    affected_tracks: List[str] = Field(default_factory=list)
    needs_clarification: bool = False
    clarification_question: Optional[str] = None
    parent_plan_id: Optional[str] = None
    validation_warnings: List[str] = Field(default_factory=list)
    created_at: datetime


class ApplyPlanResponse(BaseModel):
    plan_id: str
    status: str
    message: str
    timeline: TimelineResponse
    applied_actions_count: int


class UpdateCaptionCueRequest(BaseModel):
    text: Optional[str] = None
    start: Optional[float] = None
    end: Optional[float] = None
    speaker_name: Optional[str] = None


class SmartRecommendationsResponse(BaseModel):
    project_id: str
    recommendations_count: int
    recommendations: List[Dict[str, Any]]


class AddCaptionCueRequest(BaseModel):
    start: float = Field(..., ge=0.0)
    end: float = Field(..., ge=0.0)
    text: str = Field(..., min_length=1, max_length=1000)
    speaker_id: Optional[str] = None
    speaker_name: Optional[str] = None
    track_id: Optional[str] = None


class SplitCaptionCueRequest(BaseModel):
    split_time: float = Field(..., ge=0.0)


class MergeCaptionCuesRequest(BaseModel):
    cue_id_1: str
    cue_id_2: str


class UpdateCaptionStyleRequest(BaseModel):
    font_family: Optional[str] = None
    font_size: Optional[int] = None
    color: Optional[str] = None
    background_color: Optional[str] = None
    outline_color: Optional[str] = None
    outline_width: Optional[float] = None
    position: Optional[str] = None
    alignment: Optional[str] = None
    line_spacing: Optional[float] = None
    safe_area: Optional[bool] = None
    safe_area_margin_y: Optional[float] = None
    animation: Optional[str] = None


class ImportSubtitlesRequest(BaseModel):
    content: str = Field(..., min_length=5)
    format: str = Field("srt", description="'srt' or 'vtt'")
    language: str = Field("en", description="BCP 47 language code")


class TranslateSubtitlesRequest(BaseModel):
    target_language: str = Field(..., description="Target language: 'pcm', 'yo', 'ha', 'ig', 'en', 'fr', etc.")
    source_track_id: Optional[str] = None


class UpdateSpeakerLabelRequest(BaseModel):
    speaker_id: str
    speaker_name: str

