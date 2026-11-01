import hmac
import hashlib
import logging
from typing import Dict, Any, Optional
import httpx
from apps.api.src.core.config import settings

logger = logging.getLogger(__name__)

PRICING_PLANS = {
    "creator_pro": {
        "tier_id": "creator_pro",
        "name": "Creator Pro",
        "price_ngn": 15000,
        "price_usd": 15,
        "billing_cycle": "monthly",
        "features": [
            "Full 1080p & 4K Export",
            "Unlimited AI Natural-Language Edit Plans",
            "Adaptive FFT Background Denoise",
            "High-Contrast & Animated Captions",
            "No Watermarks",
            "Fast-Track Cloud Queue"
        ]
    },
    "studio": {
        "tier_id": "studio",
        "name": "Studio & Agency",
        "price_ngn": 45000,
        "price_usd": 45,
        "billing_cycle": "monthly",
        "features": [
            "Everything in Creator Pro",
            "Multi-Project Organization",
            "Batch Timeline Exports",
            "Custom Dialect & Vocabulary Models",
            "Priority Dedicated Worker Nodes",
            "Full Commercial License"
        ]
    }
}


class PaystackService:
    BASE_URL = "https://api.paystack.co"

    @classmethod
    async def initialize_payment(
        cls,
        email: str,
        amount_major: float,
        currency: str,
        reference: str,
        callback_url: str
    ) -> Dict[str, Any]:
        """
        Initializes a transaction with Paystack.
        Note: Paystack expects amount in Kobo for NGN (1 NGN = 100 kobo) or cents for USD.
        """
        if not settings.PAYSTACK_SECRET_KEY:
            # Dev mock fallback
            return {
                "authorization_url": f"{callback_url}?reference={reference}&status=success&mock=true",
                "reference": reference,
                "access_code": f"mock_acc_{reference[:8]}"
            }

        amount_subunits = int(amount_major * 100)
        headers = {
            "Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
            "Content-Type": "application/json"
        }
        payload = {
            "email": email,
            "amount": amount_subunits,
            "currency": currency.upper(),
            "reference": reference,
            "callback_url": callback_url
        }

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(f"{cls.BASE_URL}/transaction/initialize", headers=headers, json=payload)

        data = resp.json()
        if not resp.is_success or not data.get("status"):
            err_msg = data.get("message", "Paystack initialization failed")
            raise RuntimeError(f"Paystack error: {err_msg}")

        return data["data"]

    @classmethod
    async def verify_payment(cls, reference: str) -> Dict[str, Any]:
        """
        Verifies a transaction reference with Paystack.
        """
        if not settings.PAYSTACK_SECRET_KEY:
            # Dev mock fallback
            return {
                "status": "success",
                "reference": reference,
                "amount": 1500000,
                "currency": "NGN",
                "paid_at": "2026-10-31T18:00:00Z"
            }

        headers = {
            "Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}"
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{cls.BASE_URL}/transaction/verify/{reference}", headers=headers)

        data = resp.json()
        if not resp.is_success or not data.get("status"):
            err_msg = data.get("message", "Paystack verification failed")
            raise RuntimeError(f"Paystack error: {err_msg}")

        tx_data = data["data"]
        return {
            "status": tx_data.get("status"),  # "success", "failed", etc.
            "reference": tx_data.get("reference"),
            "amount": tx_data.get("amount", 0) / 100.0,
            "currency": tx_data.get("currency"),
            "paid_at": tx_data.get("paid_at")
        }

    @classmethod
    def verify_webhook_signature(cls, payload_bytes: bytes, signature_header: Optional[str]) -> bool:
        if not signature_header or not settings.PAYSTACK_SECRET_KEY:
            return True  # Allow in dev if key not configured
        expected_sig = hmac.new(
            settings.PAYSTACK_SECRET_KEY.encode("utf-8"),
            payload_bytes,
            hashlib.sha512
        ).hexdigest()
        return hmac.compare_digest(expected_sig, signature_header)


class FlutterwaveService:
    BASE_URL = "https://api.flutterwave.com/v3"

    @classmethod
    async def initialize_payment(
        cls,
        email: str,
        amount_major: float,
        currency: str,
        reference: str,
        redirect_url: str
    ) -> Dict[str, Any]:
        if not settings.FLUTTERWAVE_SECRET_KEY:
            return {
                "link": f"{redirect_url}?tx_ref={reference}&status=successful&mock=true",
                "reference": reference
            }

        headers = {
            "Authorization": f"Bearer {settings.FLUTTERWAVE_SECRET_KEY}",
            "Content-Type": "application/json"
        }
        payload = {
            "tx_ref": reference,
            "amount": str(amount_major),
            "currency": currency.upper(),
            "redirect_url": redirect_url,
            "customer": {"email": email},
            "customizations": {
                "title": "OmniCut Studio Subscription",
                "description": "AI Video Editor Subscription"
            }
        }

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(f"{cls.BASE_URL}/payments", headers=headers, json=payload)

        data = resp.json()
        if not resp.is_success or data.get("status") != "success":
            err_msg = data.get("message", "Flutterwave initialization failed")
            raise RuntimeError(f"Flutterwave error: {err_msg}")

        return {
            "link": data["data"]["link"],
            "reference": reference
        }

    @classmethod
    async def verify_payment(cls, reference: str, transaction_id: Optional[str] = None) -> Dict[str, Any]:
        if not settings.FLUTTERWAVE_SECRET_KEY:
            return {
                "status": "successful",
                "reference": reference,
                "amount": 15000.0,
                "currency": "NGN"
            }

        headers = {"Authorization": f"Bearer {settings.FLUTTERWAVE_SECRET_KEY}"}
        endpoint = f"{cls.BASE_URL}/transactions/verify_by_reference?tx_ref={reference}"
        if transaction_id:
            endpoint = f"{cls.BASE_URL}/transactions/{transaction_id}/verify"

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(endpoint, headers=headers)

        data = resp.json()
        if not resp.is_success or data.get("status") != "success":
            err_msg = data.get("message", "Flutterwave verification failed")
            raise RuntimeError(f"Flutterwave error: {err_msg}")

        tx = data["data"]
        return {
            "status": tx.get("status"),
            "reference": tx.get("tx_ref"),
            "amount": float(tx.get("amount", 0)),
            "currency": tx.get("currency")
        }

    @classmethod
    def verify_webhook_signature(cls, signature_header: Optional[str]) -> bool:
        if not settings.PAYMENT_WEBHOOK_SECRET or not signature_header:
            return True
        return signature_header == settings.PAYMENT_WEBHOOK_SECRET

