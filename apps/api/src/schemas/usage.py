from typing import Optional, Dict, Any
from pydantic import BaseModel, Field


class CostEstimateRequest(BaseModel):
    operation_type: str = Field(..., description="rendering, ai_analysis, upload")
    duration_seconds: float = Field(0.0, ge=0.0)
    file_size_bytes: int = Field(0, ge=0)
    resolution: str = Field("1080p", description="720p, 1080p, 4k")


class CostEstimateResponse(BaseModel):
    operation_type: str
    estimated_cost_ngn: float
    estimated_cost_usd: float
    currency_primary: str
    currency_secondary: str
    estimated_processing_time_sec: float
    details: Dict[str, Any]
    transparency_note: str


class UsageSummaryResponse(BaseModel):
    user_id: str
    total_estimated_cost_ngn: float
    total_estimated_cost_usd: float
    breakdown: Dict[str, Any]

