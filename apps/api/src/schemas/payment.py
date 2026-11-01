from datetime import datetime
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, ConfigDict, Field


class PlanResponse(BaseModel):
    tier_id: str
    name: str
    price_ngn: float
    price_usd: float
    billing_cycle: str
    features: List[str]


class InitializePaymentRequest(BaseModel):
    plan_tier: str = Field(..., description="'creator_pro' or 'studio'")
    currency: str = Field("NGN", description="'NGN' or 'USD'")
    provider: str = Field("paystack", description="'paystack' or 'flutterwave'")


class InitializePaymentResponse(BaseModel):
    checkout_url: str
    reference: str
    provider: str
    amount: float
    currency: str


class VerifyPaymentResponse(BaseModel):
    reference: str
    status: str
    plan_tier: str
    user_tier: str
    message: str


class TransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    provider: str
    reference: str
    amount: float
    currency: str
    plan_tier: str
    status: str
    paid_at: Optional[datetime] = None
    created_at: datetime

