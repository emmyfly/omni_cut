"""
Money and tier decisions must fail closed:
  * webhooks are accepted only with a valid signature, never when the signature is absent;
  * the mock gateway responses exist only when explicitly enabled (ALLOW_MOCK_PAYMENTS);
  * nothing upgrades a user's tier unless the gateway really confirmed the payment.
"""
import hashlib
import hmac
import json
import uuid
from unittest.mock import patch

import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.core.config import settings

PAYSTACK_KEY = "sk_test_not_a_real_key_for_unit_tests"
FLW_SECRET = "flw-webhook-secret-for-unit-tests"


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _tier(client, headers) -> str:
    return (await client.get("/api/v1/auth/me", headers=headers)).json()["tier"]


async def _pending_tx(client, headers, provider="paystack") -> str:
    """Creates a pending (unpaid) transaction using the explicit mock gateway."""
    with patch.object(settings, "ALLOW_MOCK_PAYMENTS", True), \
         patch.object(settings, "PAYSTACK_SECRET_KEY", None), \
         patch.object(settings, "FLUTTERWAVE_SECRET_KEY", None):
        res = await client.post(
            "/api/v1/payments/initialize", headers=headers,
            json={"plan_tier": "creator_pro", "currency": "NGN", "provider": provider},
        )
    assert res.status_code == 200, res.text
    return res.json()["reference"]


def _paystack_event(reference: str) -> bytes:
    return json.dumps({"event": "charge.success", "data": {"reference": reference, "status": "success"}}).encode()


def _sign(body: bytes) -> str:
    return hmac.new(PAYSTACK_KEY.encode(), body, hashlib.sha512).hexdigest()


# ── Mock gateway must be opt-in ───────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["paystack", "flutterwave"])
async def test_initialize_is_refused_when_no_gateway_and_mock_not_enabled(provider, make_user):
    async with _client() as c:
        headers = (await make_user("pay"))[0]
        with patch.object(settings, "ALLOW_MOCK_PAYMENTS", False), \
             patch.object(settings, "PAYSTACK_SECRET_KEY", None), \
             patch.object(settings, "FLUTTERWAVE_SECRET_KEY", None):
            res = await c.post(
                "/api/v1/payments/initialize", headers=headers,
                json={"plan_tier": "creator_pro", "currency": "NGN", "provider": provider},
            )
        assert res.status_code == 503, res.text


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["paystack", "flutterwave"])
async def test_verify_cannot_upgrade_a_tier_without_a_real_gateway(provider, make_user):
    async with _client() as c:
        headers = (await make_user("pay"))[0]
        ref = await _pending_tx(c, headers, provider)
        before = await _tier(c, headers)
        with patch.object(settings, "ALLOW_MOCK_PAYMENTS", False), \
             patch.object(settings, "PAYSTACK_SECRET_KEY", None), \
             patch.object(settings, "FLUTTERWAVE_SECRET_KEY", None):
            res = await c.get(f"/api/v1/payments/verify/{ref}", headers=headers)
        assert res.status_code == 503, res.text
        assert await _tier(c, headers) == before


# ── Paystack webhook ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_paystack_webhook_without_signature_is_rejected_even_when_a_key_is_configured(make_user):
    async with _client() as c:
        headers = (await make_user("pay"))[0]
        ref = await _pending_tx(c, headers)
        before = await _tier(c, headers)
        with patch.object(settings, "PAYSTACK_SECRET_KEY", PAYSTACK_KEY):
            res = await c.post("/api/v1/payments/webhook/paystack", content=_paystack_event(ref),
                               headers={"content-type": "application/json"})
        assert res.status_code == 401
        assert await _tier(c, headers) == before


@pytest.mark.asyncio
async def test_paystack_webhook_with_wrong_signature_is_rejected(make_user):
    async with _client() as c:
        headers = (await make_user("pay"))[0]
        ref = await _pending_tx(c, headers)
        before = await _tier(c, headers)
        with patch.object(settings, "PAYSTACK_SECRET_KEY", PAYSTACK_KEY):
            res = await c.post("/api/v1/payments/webhook/paystack", content=_paystack_event(ref),
                               headers={"content-type": "application/json", "x-paystack-signature": "0" * 128})
        assert res.status_code == 401
        assert await _tier(c, headers) == before


@pytest.mark.asyncio
async def test_paystack_webhook_is_rejected_when_no_key_is_configured_at_all(make_user):
    async with _client() as c:
        headers = (await make_user("pay"))[0]
        ref = await _pending_tx(c, headers)
        before = await _tier(c, headers)
        body = _paystack_event(ref)
        with patch.object(settings, "PAYSTACK_SECRET_KEY", None):
            res = await c.post("/api/v1/payments/webhook/paystack", content=body,
                               headers={"content-type": "application/json", "x-paystack-signature": _sign(body)})
        assert res.status_code == 401
        assert await _tier(c, headers) == before


@pytest.mark.asyncio
async def test_paystack_webhook_with_valid_signature_upgrades_the_tier(make_user):
    async with _client() as c:
        headers = (await make_user("pay"))[0]
        ref = await _pending_tx(c, headers)
        body = _paystack_event(ref)
        with patch.object(settings, "PAYSTACK_SECRET_KEY", PAYSTACK_KEY):
            res = await c.post("/api/v1/payments/webhook/paystack", content=body,
                               headers={"content-type": "application/json", "x-paystack-signature": _sign(body)})
        assert res.status_code == 200
        assert await _tier(c, headers) == "creator_pro"


# ── Flutterwave webhook ───────────────────────────────────────────────────────

def _flw_event(reference: str) -> dict:
    return {"status": "successful", "txRef": reference}


@pytest.mark.asyncio
@pytest.mark.parametrize("secret,header", [
    (FLW_SECRET, None),            # missing hash while a secret is configured
    (FLW_SECRET, "wrong-secret"),  # wrong hash
    (None, "anything"),            # no secret configured at all
    ("", None),                    # blank secret, no header
])
async def test_flutterwave_webhook_rejects_missing_wrong_or_unverifiable_hash(secret, header, make_user):
    async with _client() as c:
        headers = (await make_user("pay"))[0]
        ref = await _pending_tx(c, headers, "flutterwave")
        before = await _tier(c, headers)
        hdrs = {"verif-hash": header} if header else {}
        with patch.object(settings, "PAYMENT_WEBHOOK_SECRET", secret):
            res = await c.post("/api/v1/payments/webhook/flutterwave", json=_flw_event(ref), headers=hdrs)
        assert res.status_code == 401
        assert await _tier(c, headers) == before


@pytest.mark.asyncio
async def test_flutterwave_webhook_with_matching_hash_upgrades_the_tier(make_user):
    async with _client() as c:
        headers = (await make_user("pay"))[0]
        ref = await _pending_tx(c, headers, "flutterwave")
        with patch.object(settings, "PAYMENT_WEBHOOK_SECRET", FLW_SECRET):
            res = await c.post("/api/v1/payments/webhook/flutterwave", json=_flw_event(ref),
                               headers={"verif-hash": FLW_SECRET})
        assert res.status_code == 200
        assert await _tier(c, headers) == "creator_pro"


@pytest.mark.asyncio
async def test_flutterwave_published_default_secret_is_not_accepted_as_configured(make_user):
    """The development default is public, so it must not authenticate webhooks outside mock mode."""
    from apps.api.src.services.payment_service import DEFAULT_WEBHOOK_SECRET
    async with _client() as c:
        headers = (await make_user("pay"))[0]
        ref = await _pending_tx(c, headers, "flutterwave")
        before = await _tier(c, headers)
        with patch.object(settings, "ALLOW_MOCK_PAYMENTS", False), \
             patch.object(settings, "PAYMENT_WEBHOOK_SECRET", DEFAULT_WEBHOOK_SECRET):
            res = await c.post("/api/v1/payments/webhook/flutterwave", json=_flw_event(ref),
                               headers={"verif-hash": DEFAULT_WEBHOOK_SECRET})
        assert res.status_code == 401
        assert await _tier(c, headers) == before


def test_production_refuses_to_start_with_mock_payments_enabled():
    from apps.api.src.core.config import Settings
    s = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="e4b2d3c1" * 8,
        REQUIRE_AUTH=True,
        DATABASE_URL="postgresql+asyncpg://user:pass@db-cluster.internal:5432/omnicut",
        USE_LOCAL_STORAGE_FALLBACK=False,
        S3_ACCESS_KEY="AKIA_PROD_ACCESS_KEY",
        S3_SECRET_KEY="PROD_SECRET_KEY_NOT_DEFAULT",
        S3_BUCKET_NAME="omnicut-production-media",
        PAYMENT_WEBHOOK_SECRET="cryptographic-webhook-secret-production-key",
        CORS_ORIGINS=["https://app.omnicut.africa"],
        ALLOW_MOCK_PAYMENTS=True,
    )
    with pytest.raises(ValueError, match="ALLOW_MOCK_PAYMENTS must be false in production"):
        s.validate_production_config(strict_checks=True)
