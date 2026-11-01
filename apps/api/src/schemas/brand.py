from typing import Optional
from pydantic import BaseModel, Field, ConfigDict


class CreateBrandProfileRequest(BaseModel):
    brand_name: str = Field(..., min_length=2, max_length=255)
    logo_asset_id: Optional[str] = Field(None, description="Asset ID for brand logo image")
    primary_color: str = Field("#008751", pattern="^#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})$")
    secondary_color: str = Field("#FFFFFF", pattern="^#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})$")
    accent_color: str = Field("#FFD700", pattern="^#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})$")
    font_family: str = Field("Inter", max_length=100)
    intro_asset_id: Optional[str] = Field(None, description="Optional intro video asset ID")
    outro_asset_id: Optional[str] = Field(None, description="Optional outro video asset ID")


class UpdateBrandProfileRequest(BaseModel):
    brand_name: Optional[str] = Field(None, min_length=2, max_length=255)
    logo_asset_id: Optional[str] = None
    primary_color: Optional[str] = Field(None, pattern="^#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})$")
    secondary_color: Optional[str] = Field(None, pattern="^#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})$")
    accent_color: Optional[str] = Field(None, pattern="^#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})$")
    font_family: Optional[str] = Field(None, max_length=100)
    intro_asset_id: Optional[str] = None
    outro_asset_id: Optional[str] = None


class BrandProfileResponse(BaseModel):
    id: str
    user_id: str
    brand_name: str
    logo_asset_id: Optional[str] = None
    primary_color: str
    secondary_color: str
    accent_color: str
    font_family: str
    intro_asset_id: Optional[str] = None
    outro_asset_id: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)

