import pytest
from httpx import AsyncClient, ASGITransport
from apps.api.src.main import app
from apps.api.src.core.config import settings

# Force local storage fallback and mock payment environment
settings.USE_LOCAL_STORAGE_FALLBACK = True
settings.AI_PROVIDER = "mock"


@pytest.mark.asyncio
async def test_list_pricing_plans():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/payments/plans")
        assert res.status_code == 200
        plans = res.json()
        assert len(plans) >= 2

        plan_ids = [p["tier_id"] for p in plans]
        assert "creator_pro" in plan_ids
        assert "studio" in plan_ids

        creator_plan = next(p for p in plans if p["tier_id"] == "creator_pro")
        assert creator_plan["price_ngn"] == 15000.0
        assert creator_plan["price_usd"] == 15.0


@pytest.mark.asyncio
async def test_paystack_payment_lifecycle():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Initialize Paystack checkout
        init_res = await client.post(
            "/api/v1/payments/initialize",
            json={
                "plan_tier": "creator_pro",
                "currency": "NGN",
                "provider": "paystack"
            }
        )
        assert init_res.status_code == 200
        init_data = init_res.json()
        assert "checkout_url" in init_data
        assert init_data["provider"] == "paystack"
        assert init_data["amount"] == 15000.0
        reference = init_data["reference"]

        # 2. Verify payment & upgrade user
        verify_res = await client.get(f"/api/v1/payments/verify/{reference}")
        assert verify_res.status_code == 200
        verify_data = verify_res.json()
        assert verify_data["status"] == "success"
        assert verify_data["user_tier"] == "creator_pro"

        # 3. Verify user profile reflects new tier
        user_res = await client.get("/api/v1/auth/me")
        assert user_res.status_code == 200
        assert user_res.json()["tier"] == "creator_pro"

        # 4. Check transaction history
        tx_res = await client.get("/api/v1/payments/transactions")
        assert tx_res.status_code == 200
        txs = tx_res.json()
        assert any(t["reference"] == reference and t["status"] == "success" for t in txs)


@pytest.mark.asyncio
async def test_flutterwave_payment_lifecycle():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Initialize Flutterwave checkout
        init_res = await client.post(
            "/api/v1/payments/initialize",
            json={
                "plan_tier": "studio",
                "currency": "USD",
                "provider": "flutterwave"
            }
        )
        assert init_res.status_code == 200
        init_data = init_res.json()
        assert init_data["provider"] == "flutterwave"
        assert init_data["amount"] == 45.0
        reference = init_data["reference"]

        # 2. Verify payment
        verify_res = await client.get(f"/api/v1/payments/verify/{reference}")
        assert verify_res.status_code == 200
        verify_data = verify_res.json()
        assert verify_data["status"] == "success"
        assert verify_data["user_tier"] == "studio"


@pytest.mark.asyncio
async def test_paystack_webhook():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Initialize a transaction first
        init_res = await client.post(
            "/api/v1/payments/initialize",
            json={
                "plan_tier": "creator_pro",
                "currency": "NGN",
                "provider": "paystack"
            }
        )
        assert init_res.status_code == 200
        reference = init_res.json()["reference"]

        # Post mock webhook event
        webhook_payload = {
            "event": "charge.success",
            "data": {
                "reference": reference,
                "amount": 1500000,
                "currency": "NGN",
                "status": "success"
            }
        }
        # Webhooks are only trusted with a valid HMAC-SHA512 signature made with the gateway key.
        import hashlib, hmac, json
        from unittest.mock import patch
        test_key = "sk_test_webhook_signing_key_for_unit_tests"
        body = json.dumps(webhook_payload).encode()
        signature = hmac.new(test_key.encode(), body, hashlib.sha512).hexdigest()
        with patch.object(settings, "PAYSTACK_SECRET_KEY", test_key):
            wb_res = await client.post(
                "/api/v1/payments/webhook/paystack",
                content=body,
                headers={"content-type": "application/json", "x-paystack-signature": signature},
            )
        assert wb_res.status_code == 200
        assert wb_res.json()["status"] == "ok"

