import pytest
from httpx import AsyncClient, ASGITransport
from apps.api.src.main import app
from apps.api.src.core.config import settings

settings.USE_LOCAL_STORAGE_FALLBACK = True
settings.AI_PROVIDER = "mock"


@pytest.mark.asyncio
async def test_list_and_get_templates_api():
    """Verifies listing built-in templates and category filtering."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. List all templates
        res = await client.get("/api/v1/templates")
        assert res.status_code == 200
        templates = res.json()
        assert len(templates) >= 7

        # 2. Filter by category
        res_cat = await client.get("/api/v1/templates?category=small_business")
        assert res_cat.status_code == 200
        biz_templates = res_cat.json()
        assert len(biz_templates) >= 1
        assert biz_templates[0]["category"] == "small_business"

        # 3. Get single template details
        res_single = await client.get("/api/v1/templates/tpl_small_biz_ad")
        assert res_single.status_code == 200
        tmpl = res_single.json()
        assert tmpl["id"] == "tpl_small_biz_ad"
        assert len(tmpl["placeholders"]) > 0


@pytest.mark.asyncio
async def test_create_and_delete_custom_template_api():
    """Verifies saving an existing project as a reusable custom template."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create base project
        p_res = await client.post("/api/v1/projects", json={"title": "Custom Source Project", "aspect_ratio": "9:16"})
        assert p_res.status_code in [200, 201]
        proj_data = p_res.json()
        project_id = proj_data["id"]

        # Save as Template
        t_res = await client.post("/api/v1/templates", json={
            "title": "My Lagos Agency Template",
            "category": "small_business",
            "description": "Custom workflow for client promotions",
            "project_id": project_id,
            "recommended_aspect_ratio": "9:16",
            "recommended_duration_seconds": 20.0,
            "tags": ["agency", "custom"]
        })
        assert t_res.status_code == 201
        created_tmpl = t_res.json()
        tmpl_id = created_tmpl["id"]
        assert created_tmpl["title"] == "My Lagos Agency Template"
        assert created_tmpl["is_system"] is False

        # Delete Custom Template
        del_res = await client.delete(f"/api/v1/templates/{tmpl_id}")
        assert del_res.status_code == 200
        assert del_res.json()["status"] == "deleted"


@pytest.mark.asyncio
async def test_template_instantiation_api():
    """Verifies instantiating a template into a new executable project with media replacements."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Initialize user asset
        a_res = await client.post("/api/v1/assets/init-upload", json={
            "project_id": "",
            "file_name": "boutique_hero.mp4",
            "file_size_bytes": 1024 * 500,
            "mime_type": "video/mp4"
        })
        assert a_res.status_code == 200
        asset_id = a_res.json()["asset_id"]

        # 2. Instantiate small business template
        inst_res = await client.post("/api/v1/templates/tpl_small_biz_ad/instantiate", json={
            "project_title": "Lekki Store Flash Sale",
            "media_replacements": {
                "slot_media_hero": asset_id,
                "slot_media_offer": asset_id
            },
            "text_replacements": {
                "cue_headline": "50% Off Everything Today!"
            },
            "aspect_ratio": "9:16"
        })
        assert inst_res.status_code == 200
        inst_data = inst_res.json()
        assert inst_data["status"] == "created"
        assert inst_data["title"] == "Lekki Store Flash Sale"
        assert inst_data["project_id"]
        assert inst_data["timeline_id"]


@pytest.mark.asyncio
async def test_brand_profiles_crud_and_apply_api():
    """Verifies brand profile management and applying brand identity to a project."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create Brand Profile
        b_res = await client.post("/api/v1/branding", json={
            "brand_name": "Eko Media Works",
            "primary_color": "#008751",
            "secondary_color": "#FFFFFF",
            "accent_color": "#FFD700",
            "font_family": "Montserrat"
        })
        assert b_res.status_code == 201
        brand_data = b_res.json()
        brand_id = brand_data["id"]
        assert brand_data["brand_name"] == "Eko Media Works"

        # 2. List Brand Profiles
        list_res = await client.get("/api/v1/branding")
        assert list_res.status_code == 200
        assert any(b["id"] == brand_id for b in list_res.json())

        # 3. Update Brand Profile
        upd_res = await client.put(f"/api/v1/branding/{brand_id}", json={
            "brand_name": "Eko Media Global",
            "font_family": "Cabinet Grotesk"
        })
        assert upd_res.status_code == 200
        assert upd_res.json()["brand_name"] == "Eko Media Global"

        # 4. Apply Brand to an existing project
        p_res = await client.post("/api/v1/projects", json={"title": "Brand Test Project", "aspect_ratio": "16:9"})
        proj_id = p_res.json()["id"]

        apply_res = await client.post(f"/api/v1/branding/{brand_id}/apply-to-project/{proj_id}")
        assert apply_res.status_code == 200
        assert apply_res.json()["status"] == "applied"

        # 5. Delete Brand Profile
        del_res = await client.delete(f"/api/v1/branding/{brand_id}")
        assert del_res.status_code == 200


@pytest.mark.asyncio
async def test_export_presets_api():
    """Verifies export presets endpoint for social platforms."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/edits/export-presets")
        assert res.status_code == 200
        presets = res.json()
        assert len(presets) >= 4
        keys = [p["key"] for p in presets]
        assert "9:16" in keys
        assert "whatsapp_status_9_16" in keys


@pytest.mark.asyncio
async def test_cost_estimation_and_usage_summary_api():
    """Verifies transparent cost estimation and usage reporting."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Estimate render cost for a 60-second video
        est_res = await client.post("/api/v1/usage/estimate", json={
            "operation_type": "rendering",
            "duration_seconds": 60.0,
            "resolution": "1080p"
        })
        assert est_res.status_code == 200
        est_data = est_res.json()
        assert est_data["estimated_cost_ngn"] > 0
        assert est_data["currency_primary"] == "NGN"
        assert est_data["estimated_processing_time_sec"] > 0

        # Estimate AI transcription cost
        ai_res = await client.post("/api/v1/usage/estimate", json={
            "operation_type": "ai_analysis",
            "duration_seconds": 120.0
        })
        assert ai_res.status_code == 200
        assert ai_res.json()["estimated_cost_ngn"] > 0

        # Get Usage Summary
        sum_res = await client.get("/api/v1/usage/summary")
        assert sum_res.status_code == 200
        sum_data = sum_res.json()
        assert "total_estimated_cost_ngn" in sum_data


@pytest.mark.asyncio
async def test_localization_and_glyph_validation_api():
    """Verifies locales endpoint and African language Unicode glyph validation."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Locales list
        loc_res = await client.get("/api/v1/localization/locales")
        assert loc_res.status_code == 200
        codes = [l["code"] for l in loc_res.json()]
        assert "en" in codes
        assert "pcm" in codes
        assert "yo" in codes
        assert "ha" in codes
        assert "ig" in codes

        # 2. Translations dictionary
        tr_res = await client.get("/api/v1/localization/translations/pcm")
        assert tr_res.status_code == 200
        assert "strings" in tr_res.json()
        assert "btn_export" in tr_res.json()["strings"]

        # 3. Glyph validation endpoint
        glyph_res = await client.post("/api/v1/localization/validate-glyphs", json={
            "text": "Ẹ káàbọ̀ sí ilé iṣẹ́ fídíò wa"
        })
        assert glyph_res.status_code == 200
        assert glyph_res.json()["is_valid_unicode"] is True
        assert glyph_res.json()["has_extended_glyphs"] is True


@pytest.mark.asyncio
async def test_asset_upload_status_recovery_api():
    """Verifies upload status recovery endpoint for low-bandwidth resumable uploads."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create asset
        a_res = await client.post("/api/v1/assets/init-upload", json={
            "project_id": "",
            "file_name": "lagos_traffic_broll.mp4",
            "file_size_bytes": 1024 * 1024 * 5,
            "mime_type": "video/mp4"
        })
        asset_id = a_res.json()["asset_id"]

        # Check status
        st_res = await client.get(f"/api/v1/assets/{asset_id}/upload-status")
        assert st_res.status_code == 200
        st_data = st_res.json()
        assert st_data["asset_id"] == asset_id
        assert st_data["expected_bytes"] == 1024 * 1024 * 5
        assert st_data["resumable"] is True

