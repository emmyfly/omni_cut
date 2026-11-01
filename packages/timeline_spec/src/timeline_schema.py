from enum import Enum
from typing import List, Optional, Dict, Any, Literal
from pydantic import BaseModel, Field, model_validator


class TrackType(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"
    CAPTION = "caption"
    EFFECT = "effect"


class AspectRatio(str, Enum):
    HORIZONTAL_16_9 = "16:9"
    VERTICAL_9_16 = "9:16"
    SQUARE_1_1 = "1:1"
    PORTRAIT_4_5 = "4:5"


class TransitionType(str, Enum):
    """
    Supported transition types for the video rendering engine:
    Cut, Crossfade, Fade in, Fade out, Dip to black.
    """
    NONE = "none"
    CUT = "cut"
    CROSSFADE = "crossfade"
    DISSOLVE = "dissolve"
    FADE_IN = "fade_in"
    FADE_OUT = "fade_out"
    DIP_TO_BLACK = "dip_to_black"
    FADE_TO_BLACK = "fade_to_black"
    FADE_TO_WHITE = "fade_to_white"


class Transition(BaseModel):
    """
    Architectural specification for clip-to-clip or track transitions.
    Deferred rendering readiness model: preserved in timeline projects.
    """
    id: str
    type: TransitionType = TransitionType.NONE
    duration_seconds: float = Field(0.5, ge=0.0, le=10.0)
    from_clip_id: Optional[str] = Field(default=None, description="Outgoing clip ID")
    to_clip_id: Optional[str] = Field(default=None, description="Incoming clip ID")
    alignment: Literal["center", "start", "end"] = "center"
    parameters: Dict[str, Any] = Field(default_factory=dict)


class CropArea(BaseModel):
    top: float = Field(0.0, ge=0.0)
    bottom: float = Field(0.0, ge=0.0)
    left: float = Field(0.0, ge=0.0)
    right: float = Field(0.0, ge=0.0)


class ClipTransform(BaseModel):
    scale: float = 1.0
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    crop: Optional[CropArea] = None


class Clip(BaseModel):
    id: str
    asset_id: str
    timeline_in: float = Field(..., ge=0.0, description="Start time on the project timeline in seconds")
    timeline_out: float = Field(..., ge=0.0, description="End time on the project timeline in seconds")
    source_in: float = Field(..., ge=0.0, description="Start cut time in the source asset in seconds")
    source_out: float = Field(..., ge=0.0, description="End cut time in the source asset in seconds")
    speed: float = Field(1.0, gt=0.0, le=10.0)
    volume: float = Field(1.0, ge=0.0, le=4.0)
    name: Optional[str] = None
    transforms: Optional[ClipTransform] = None
    # Multi-track rendering readiness: transition attachments
    transition_in: Optional[Transition] = None
    transition_out: Optional[Transition] = None

    @model_validator(mode="after")
    def validate_clip_boundaries(self) -> "Clip":
        if self.timeline_out <= self.timeline_in:
            raise ValueError(f"timeline_out ({self.timeline_out}) must be greater than timeline_in ({self.timeline_in})")
        if self.source_out <= self.source_in:
            raise ValueError(f"source_out ({self.source_out}) must be greater than source_in ({self.source_in})")
        return self


class CaptionStyle(BaseModel):
    font_family: str = "Inter"
    font_size: int = 42
    color: str = "#FFFFFF"
    background_color: Optional[str] = "rgba(0, 0, 0, 0.6)"
    highlight_color: Optional[str] = "#FFD700"
    outline_color: Optional[str] = "#000000"
    outline_width: float = 2.0
    position: Literal["bottom", "top", "center"] = "bottom"
    alignment: Literal["left", "center", "right"] = "center"
    line_spacing: float = 1.2
    safe_area: bool = True
    safe_area_margin_y: float = 0.08
    animation: Literal["none", "pop", "typewriter", "karaoke"] = "pop"
    speaker_color: Optional[str] = None


class CaptionCue(BaseModel):
    id: str
    start: float = Field(..., ge=0.0)
    end: float = Field(..., ge=0.0)
    text: str
    style: Optional[CaptionStyle] = None
    # Multi-speaker transcription readiness: speaker identity and confidence scores
    speaker_id: Optional[str] = Field(default=None, description="Speaker identifier for diarization (e.g. 'speaker_0')")
    speaker_name: Optional[str] = Field(default=None, description="Human-readable speaker label (e.g. 'Speaker 1' or 'Host')")
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0, description="Confidence score from 0.0 to 1.0")
    words: Optional[List[Dict[str, Any]]] = Field(default=None, description="Optional word-level timestamps and speaker tags")


class Track(BaseModel):
    id: str
    name: str
    type: TrackType
    muted: bool = False
    locked: bool = False
    order: int = 0
    clips: List[Clip] = Field(default_factory=list)
    cues: Optional[List[CaptionCue]] = Field(default_factory=list)
    # Multi-speaker readiness: track associated with a specific speaker
    speaker_id: Optional[str] = Field(default=None, description="Dedicated speaker ID for multi-speaker caption tracks")
    # Multilingual subtitle readiness: language code, translation tracking
    language: Optional[str] = Field(default="en", description="BCP 47 language code, e.g. 'en', 'pcm', 'yo', 'ha', 'ig'")
    is_original: bool = Field(default=True, description="Whether this is the original or a translated subtitle track")
    source_track_id: Optional[str] = Field(default=None, description="Original track ID if this is a translation")
    # Multi-track rendering readiness: track transitions collection
    transitions: Optional[List[Transition]] = Field(default_factory=list)


class CanvasConfig(BaseModel):
    width: int = Field(1920, gt=0)
    height: int = Field(1080, gt=0)
    fps: float = Field(30.0, gt=0.0)
    aspect_ratio: AspectRatio = AspectRatio.HORIZONTAL_16_9


class TimelineData(BaseModel):
    version: int = 1
    canvas: CanvasConfig = Field(default_factory=CanvasConfig)
    duration_seconds: float = Field(0.0, ge=0.0)
    tracks: List[Track] = Field(default_factory=list)


class EditActionType(str, Enum):
    REMOVE_INTERVAL = "REMOVE_INTERVAL"
    SPLIT_CLIP = "SPLIT_CLIP"
    TRIM_CLIP = "TRIM_CLIP"
    APPLY_ASPECT_RATIO = "APPLY_ASPECT_RATIO"
    ADD_CAPTION_TRACK = "ADD_CAPTION_TRACK"
    REMOVE_SILENCE = "REMOVE_SILENCE"
    ENHANCE_AUDIO = "ENHANCE_AUDIO"
    MUTE_AUDIO = "MUTE_AUDIO"
    CREATE_HIGHLIGHT = "CREATE_HIGHLIGHT"
    REORDER_CLIPS = "REORDER_CLIPS"
    ADD_TRANSITION = "ADD_TRANSITION"


class EditAction(BaseModel):
    action_type: EditActionType
    description: str
    parameters: Dict[str, Any] = Field(default_factory=dict)


class ProposedEditPlan(BaseModel):
    id: str
    project_id: str
    user_prompt: str
    summary: str
    actions: List[EditAction]
    estimated_duration_delta: float = 0.0
    affected_tracks: List[str] = Field(default_factory=list)
    needs_clarification: bool = False
    clarification_question: Optional[str] = None
    parent_plan_id: Optional[str] = None
    validation_warnings: List[str] = Field(default_factory=list)
