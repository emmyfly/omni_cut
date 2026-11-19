import uuid
from datetime import datetime, timezone
from typing import List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Request, Header, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.payment import PaymentTransaction
from apps.api.src.core.security import get_current_user
from apps.api.src.core.config import settings
from apps.api.src.services.payment_service import (
    PRICING_PLANS,
    PaystackService,
    FlutterwaveService,
    PaymentGatewayNotConfigured,
)
from apps.api.src.schemas.payment import (
    PlanResponse,
    InitializePaymentRequest,
    InitializePaymentResponse,
    VerifyPaymentResponse,
    TransactionResponse
)

router = APIRouter(prefix="/payments", tags=["Regional African Payments"])


@router.get("/plans", response_model=List[PlanResponse])
async def list_plans():
    """Returns available subscription tiers in Nigerian Naira (NGN) and USD."""
    return [PlanResponse(**plan) for plan in PRICING_PLANS.values()]


@router.post("/initialize", response_model=InitializePaymentResponse)
async def initialize_payment(
    payload: InitializePaymentRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Initializes a payment session with Paystack or Flutterwave.
    """
    plan = PRICING_PLANS.get(payload.plan_tier)
    if not plan:
        raise HTTPException(status_code=400, detail="Invalid plan tier specified")

    currency = payload.currency.upper()
    amount = float(plan["price_ngn"] if currency == "NGN" else plan["price_usd"])
    provider = payload.provider.lower()
    if provider not in ["paystack", "flutterwave"]:
        raise HTTPException(status_code=400, detail="Supported payment providers are 'paystack' and 'flutterwave'")

    reference = f"omni_{uuid.uuid4().hex[:12]}"
    callback_url = f"{settings.FRONTEND_URL}/billing?reference={reference}&provider={provider}"

    try:
        if provider == "paystack":
            init_res = await PaystackService.initialize_payment(
                email=current_user.email,
                amount_major=amount,
                currency=currency,
                reference=reference,
                callback_url=callback_url
            )
            checkout_url = init_res.get("authorization_url", callback_url)
        else:
            init_res = await FlutterwaveService.initialize_payment(
                email=current_user.email,
                amount_major=amount,
                currency=currency,
                reference=reference,
                redirect_url=callback_url
            )
            checkout_url = init_res.get("link", callback_url)
    except PaymentGatewayNotConfigured:
        raise HTTPException(status_code=503, detail="Payments are temporarily unavailable.")

    # Persist pending transaction
    tx = PaymentTransaction(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        provider=provider,
        reference=reference,
        amount=amount,
        currency=currency,
        plan_tier=payload.plan_tier,
        status="pending",
        metadata_json={"init_response": init_res}
    )
    db.add(tx)
    await db.commit()
    await db.refresh(tx)

    return InitializePaymentResponse(
        checkout_url=checkout_url,
        reference=reference,
        provider=provider,
        amount=amount,
        currency=currency
    )


@router.get("/verify/{reference}", response_model=VerifyPaymentResponse)
async def verify_payment(
    reference: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Verifies a transaction with the payment gateway and upgrades user tier upon success.
    """
    stmt = select(PaymentTransaction).where(
        PaymentTransaction.reference == reference,
        PaymentTransaction.user_id == current_user.id
    )
    res = await db.execute(stmt)
    tx = res.scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction reference not found")

    if tx.status == "success":
        return VerifyPaymentResponse(
            reference=tx.reference,
            status="success",
            plan_tier=tx.plan_tier,
            user_tier=current_user.tier,
            message="Payment already verified and active."
        )

    # Verify with appropriate provider
    try:
        if tx.provider == "paystack":
            verify_res = await PaystackService.verify_payment(reference)
            is_success = verify_res.get("status") == "success"
        else:
            verify_res = await FlutterwaveService.verify_payment(reference)
            is_success = verify_res.get("status") in ["successful", "success"]
    except PaymentGatewayNotConfigured:
        raise HTTPException(status_code=503, detail="Payments are temporarily unavailable.")

    if is_success:
        tx.status = "success"
        tx.paid_at = datetime.now(timezone.utc)
        current_user.tier = tx.plan_tier
        await db.commit()
        await db.refresh(tx)
        await db.refresh(current_user)

        return VerifyPaymentResponse(
            reference=tx.reference,
            status="success",
            plan_tier=tx.plan_tier,
            user_tier=current_user.tier,
            message=f"Payment verified successfully! Account upgraded to {tx.plan_tier}."
        )
    else:
        tx.status = "failed"
        await db.commit()
        raise HTTPException(status_code=400, detail="Payment verification failed or pending")


@router.post("/webhook/{provider}")
async def handle_payment_webhook(
    provider: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_paystack_signature: str = Header(None),
    verif_hash: str = Header(None)
):
    """
    Handles asynchronous webhook notifications from Paystack and Flutterwave.
    """
    body = await request.body()
    prov = provider.lower()

    if prov == "paystack":
        if not PaystackService.verify_webhook_signature(body, x_paystack_signature):
            raise HTTPException(status_code=401, detail="Invalid Paystack signature")
        event_data = await request.json()
        if event_data.get("event") == "charge.success":
            data = event_data.get("data", {})
            ref = data.get("reference")
            if ref:
                stmt = select(PaymentTransaction).where(PaymentTransaction.reference == ref)
                res = await db.execute(stmt)
                tx = res.scalar_one_or_none()
                if tx and tx.status != "success":
                    tx.status = "success"
                    tx.paid_at = datetime.now(timezone.utc)
                    # Upgrade user
                    u_stmt = select(User).where(User.id == tx.user_id)
                    u_res = await db.execute(u_stmt)
                    user = u_res.scalar_one_or_none()
                    if user:
                        user.tier = tx.plan_tier
                    await db.commit()

    elif prov == "flutterwave":
        if not FlutterwaveService.verify_webhook_signature(verif_hash):
            raise HTTPException(status_code=401, detail="Invalid Flutterwave hash")
        event_data = await request.json()
        if event_data.get("status") == "successful":
            ref = event_data.get("txRef") or event_data.get("data", {}).get("tx_ref")
            if ref:
                stmt = select(PaymentTransaction).where(PaymentTransaction.reference == ref)
                res = await db.execute(stmt)
                tx = res.scalar_one_or_none()
                if tx and tx.status != "success":
                    tx.status = "success"
                    tx.paid_at = datetime.now(timezone.utc)
                    u_stmt = select(User).where(User.id == tx.user_id)
                    u_res = await db.execute(u_stmt)
                    user = u_res.scalar_one_or_none()
                    if user:
                        user.tier = tx.plan_tier
                    await db.commit()

    return {"status": "ok"}


@router.get("/transactions", response_model=List[TransactionResponse])
async def list_user_transactions(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Returns payment history for the authenticated user."""
    stmt = (
        select(PaymentTransaction)
        .where(PaymentTransaction.user_id == current_user.id)
        .order_by(desc(PaymentTransaction.created_at))
    )
    res = await db.execute(stmt)
    return res.scalars().all()

