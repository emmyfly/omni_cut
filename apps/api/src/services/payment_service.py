import hmac
import hashlib
import logging
from typing import Dict, Any, Optional
import httpx
from apps.api.src.core.config import settings

logger = logging.getLogger(__name__)

DEFAULT_WEBHOOK_SECRET = "dev-webhook-secret-key-123"


class PaymentGatewayNotConfigured(RuntimeError):
    """A gateway call was needed but no credentials exist and mock mode is not enabled."""


def _use_real_gateway(secret_key: Optional[str], gateway: str) -> bool:
    """
    True when real credentials exist. False only when mock responses were explicitly enabled
    (ALLOW_MOCK_PAYMENTS, development and tests). Otherwise raises, so a missing key can never
    turn into a payment that looks successful.
    """
    if secret_key:
        return True
    if settings.ALLOW_MOCK_PAYMENTS:
        return False
    raise PaymentGatewayNotConfigured(f"{gateway} is not configured")


def _flutterwave_webhook_secret() -> Optional[str]:
    """The configured webhook secret; the published development default does not count as configured."""
    secret = settings.PAYMENT_WEBHOOK_SECRET
    if not secret:
        return None
    if secret == DEFAULT_WEBHOOK_SECRET and not settings.ALLOW_MOCK_PAYMENTS:
        return None
    return secret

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
        if not _use_real_gateway(settings.PAYSTACK_SECRET_KEY, "Paystack"):
            # Explicit dev/test mock (ALLOW_MOCK_PAYMENTS)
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
        if not _use_real_gateway(settings.PAYSTACK_SECRET_KEY, "Paystack"):
            # Explicit dev/test mock (ALLOW_MOCK_PAYMENTS)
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
        # Fail closed: an event is trusted only if it carries a valid signature made with our key.
        if not signature_header or not settings.PAYSTACK_SECRET_KEY:
            return False
        expected_sig = hmac.new(
            settings.PAYSTACK_SECRET_KEY.encode("utf-8"),
            payload_bytes,
            hashlib.sha512
        ).hexdigest()
        return hmac.compare_digest(expected_sig.encode("utf-8"), signature_header.encode("utf-8"))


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
        if not _use_real_gateway(settings.FLUTTERWAVE_SECRET_KEY, "Flutterwave"):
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
        if not _use_real_gateway(settings.FLUTTERWAVE_SECRET_KEY, "Flutterwave"):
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
        # Fail closed: no configured secret, or no hash on the request, means the event is not trusted.
        secret = _flutterwave_webhook_secret()
        if not secret or not signature_header:
            return False
        return hmac.compare_digest(signature_header.encode("utf-8"), secret.encode("utf-8"))

