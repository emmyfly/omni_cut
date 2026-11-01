from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, ConfigDict


class PlaceholderSlot(BaseModel):
    id: str
    type: str  # "video" | "image" | "text" | "audio"
    name: str
    recommended_duration: Optional[float] = None
    description: Optional[str] = None
    default_text: Optional[str] = None
    max_length: Optional[int] = None


class CreateTemplateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    category: str = Field(..., description="small_business, product_promo, events, education, creator_intro, testimonials, social_short")
    description: Optional[str] = Field(None, max_length=1000)
    project_id: Optional[str] = Field(None, description="Optional existing project ID to save as a reusable template")
    recommended_aspect_ratio: str = Field("9:16", pattern="^(9:16|16:9|1:1|4:5)$")
    recommended_duration_seconds: float = Field(15.0, gt=0.0)
    tags: List[str] = Field(default_factory=list)
    placeholders: List[Dict[str, Any]] = Field(default_factory=list)
    tracks_template: Optional[Dict[str, Any]] = None


class TemplateResponse(BaseModel):
    id: str
    title: str
    category: str
    description: Optional[str] = None
    thumbnail_url: Optional[str] = None
    recommended_aspect_ratio: str
    recommended_duration_seconds: float
    tags: List[str] = []
    placeholders: List[Dict[str, Any]] = []
    tracks_template: Dict[str, Any] = {}
    is_system: bool = False
    brand_overrides_supported: bool = True
    user_id: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


class InstantiateTemplateRequest(BaseModel):
    project_title: str = Field(..., min_length=1, max_length=255)
    media_replacements: Dict[str, str] = Field(..., description="Mapping of placeholder slot ID or asset ID to user asset ID")
    text_replacements: Optional[Dict[str, str]] = Field(default=None, description="Mapping of placeholder text slot ID to new text")
    brand_profile_id: Optional[str] = Field(default=None, description="Optional BrandProfile ID to automatically inject branding")
    aspect_ratio: Optional[str] = Field(default=None, pattern="^(9:16|16:9|1:1|4:5)$")


class InstantiateTemplateResponse(BaseModel):
    status: str
    project_id: str
    title: str
    timeline_id: str
    duration_seconds: float
    aspect_ratio: str
    tracks_count: int
    applied_branding: Optional[str] = None

