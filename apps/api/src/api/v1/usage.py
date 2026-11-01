from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.schemas.usage import (
    CostEstimateRequest,
    CostEstimateResponse,
    UsageSummaryResponse
)
from apps.api.src.services.usage_service import UsageService
from apps.api.src.core.security import get_current_user

router = APIRouter(prefix="/usage", tags=["Cost & Usage Transparency"])


@router.post("/estimate", response_model=CostEstimateResponse)
async def estimate_operation_cost(
    payload: CostEstimateRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Returns upfront cost estimates in NGN and USD along with estimated processing times
    prior to submitting expensive render or AI jobs.
    """
    est = UsageService.estimate_cost(
        operation_type=payload.operation_type,
        duration_seconds=payload.duration_seconds,
        file_size_bytes=payload.file_size_bytes,
        resolution=payload.resolution
    )
    return CostEstimateResponse(**est)


@router.get("/summary", response_model=UsageSummaryResponse)
async def get_usage_summary(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Retrieves transparent compute and storage usage totals for the authenticated creator.
    """
    summary = await UsageService.get_user_summary(db, current_user.id)
    return UsageSummaryResponse(**summary)

