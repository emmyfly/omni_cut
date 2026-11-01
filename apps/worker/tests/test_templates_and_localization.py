import os
import subprocess
import tempfile
import pytest
from apps.worker.src.media.template_engine import TemplateEngine, BUILT_IN_TEMPLATES
from apps.worker.src.media.format_presets import FormatPresetManager
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine
from apps.api.src.services.localization_service import LocalizationService
from packages.timeline_spec.src.timeline_schema import TrackType, AspectRatio


def test_built_in_templates_coverage():
    """Verifies that all 7 required template categories are defined and valid."""
    required_categories = [
        "small_business",
        "product_promo",
        "events",
        "education",
        "creator_intro",
        "testimonials",
        "social_short"
    ]
    all_templates = TemplateEngine.get_built_in_templates()
    assert len(all_templates) >= 7

    found_categories = {t["category"].lower() for t in all_templates}
    for cat in required_categories:
        assert cat in found_categories, f"Missing required template category: {cat}"

    # Verify each template has required structure
    for tmpl in all_templates:
        assert tmpl["id"]
        assert tmpl["title"]
        assert tmpl["recommended_aspect_ratio"] in ["9:16", "16:9", "1:1", "4:5"]
        assert tmpl["recommended_duration_seconds"] > 0
        assert "tracks_template" in tmpl
        assert len(tmpl["placeholders"]) > 0


def test_template_instantiation_with_branding_and_aspect_ratio():
    """Verifies customizing template with asset replacements, text overrides, brand kit, and aspect ratio."""
    tmpl = TemplateEngine.get_template_by_id("tpl_small_biz_ad")
    assert tmpl is not None

    media_map = {
        "slot_media_hero": "asset_hero_123",
        "slot_media_offer": "asset_offer_456"
    }
    text_map = {
        "cue_headline": "Special Promo for Lagos Creators",
        "cue_cta": "Call Us or Visit Our Lekki Branch"
    }
    brand_profile = {
        "brand_name": "Naija Trendsetters",
        "font_family": "Cabinet Grotesk",
        "primary_color": "#008751",
        "accent_color": "#FFD700",
        "intro_asset_id": "asset_intro_789",
        "outro_asset_id": "asset_outro_999"
    }

    instantiated = TemplateEngine.instantiate_template(
        template_data=tmpl,
        media_replacements=media_map,
        text_replacements=text_map,
        brand_profile=brand_profile,
        aspect_ratio_override="1:1",
        asset_duration_map={
            "asset_hero_123": 10.0,
            "asset_offer_456": 8.0,
            "asset_intro_789": 3.0,
            "asset_outro_999": 3.0
        }
    )

    # Check Canvas Aspect Ratio
    assert instantiated.canvas.aspect_ratio == AspectRatio.SQUARE_1_1
    assert instantiated.canvas.width == 1080
    assert instantiated.canvas.height == 1080

    # Check Video Clips
    v_track = next(t for t in instantiated.tracks if t.type == TrackType.VIDEO)
    clip_assets = [c.asset_id for c in v_track.clips]
    assert "asset_intro_789" in clip_assets
    assert "asset_hero_123" in clip_assets
    assert "asset_offer_456" in clip_assets
    assert "asset_outro_999" in clip_assets

    # Check Brand Styling & Text Replacement in Cues
    cap_track = next(t for t in instantiated.tracks if t.type == TrackType.CAPTION)
    cue_texts = [c.text for c in cap_track.cues]
    assert "Special Promo for Lagos Creators" in cue_texts
    for cue in cap_track.cues:
        assert cue.style.font_family == "Cabinet Grotesk"
        assert cue.style.color == "#008751"


def test_social_media_format_presets():
    """Verifies preset manager returns social media formats (9:16, 1:1, 16:9, WhatsApp, etc.)."""
    presets = FormatPresetManager.list_presets()
    assert len(presets) >= 4
    keys = [p["key"] for p in presets]
    assert "9:16" in keys
    assert "1:1" in keys
    assert "16:9" in keys
    assert "whatsapp_status_9_16" in keys

    wa_preset = FormatPresetManager.get_preset("whatsapp_status_9_16")
    assert wa_preset["width"] == 720
    assert wa_preset["height"] == 1280
    assert wa_preset["max_recommended_duration_sec"] == 30.0


def test_african_language_glyph_validation():
    """Verifies Unicode text validation for Yorùbá, Hausa, and Igbo characters and diacritics."""
    yoruba_text = "Ẹ káàbọ̀ sí ilé iṣẹ́ fídíò wa ní Èkó"  # Includes ẹ, à, ọ̀, é
    hausa_text = "Barka da zuwa, ɓangaren gyaran bidiyo na ƙwarewa"  # Includes ɓ, ƙ
    igbo_text = "Nnọọ na ụlọ ọrụ anyị, anyị na-emepụta vidiyo dị mma"  # Includes ọ, ụ, ị

    res_yo = LocalizationService.verify_african_glyph_coverage(yoruba_text)
    assert res_yo["is_valid_unicode"] is True
    assert res_yo["has_extended_glyphs"] is True
    assert res_yo["special_glyphs_count"] > 0

    res_ha = LocalizationService.verify_african_glyph_coverage(hausa_text)
    assert res_ha["is_valid_unicode"] is True
    assert res_ha["has_extended_glyphs"] is True

    res_ig = LocalizationService.verify_african_glyph_coverage(igbo_text)
    assert res_ig["is_valid_unicode"] is True
    assert res_ig["has_extended_glyphs"] is True


def test_render_customized_template_end_to_end():
    """Verifies rendering a customized template into an MP4 video using the existing FFmpeg pipeline."""
    with tempfile.TemporaryDirectory() as temp_dir:
        # Create 2 short test video clips
        clip1_path = os.path.join(temp_dir, "clip1.mp4")
        clip2_path = os.path.join(temp_dir, "clip2.mp4")
        out_path = os.path.join(temp_dir, "rendered_template.mp4")

        subprocess.run([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=1.5:r=25",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
            "-c:v", "libx264", "-c:a", "aac",
            clip1_path
        ], check=True, capture_output=True)

        subprocess.run([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=green:s=320x240:d=1.5:r=25",
            "-f", "lavfi", "-i", "sine=frequency=880:duration=1.5",
            "-c:v", "libx264", "-c:a", "aac",
            clip2_path
        ], check=True, capture_output=True)

        # Instantiate a product promo template
        tmpl = TemplateEngine.get_template_by_id("tpl_product_promo")
        instantiated = TemplateEngine.instantiate_template(
            template_data=tmpl,
            media_replacements={"slot_media_product": "user_clip_1"},
            text_replacements={"cue_prod_title": "Ẹ káàbọ̀: Quality Guaranteed"},
            aspect_ratio_override="1:1",
            asset_duration_map={"user_clip_1": 1.5}
        )

        # Scale canvas down for test speed
        instantiated.canvas.width = 320
        instantiated.canvas.height = 320
        instantiated.duration_seconds = 1.5

        # Render using the existing FFmpeg render engine
        out_info = FFmpegRenderEngine.render_timeline(
            timeline=instantiated,
            asset_file_map={"user_clip_1": clip1_path},
            output_file_path=out_path,
            target_preset="ultrafast",
            target_crf=26
        )

        assert os.path.exists(out_path)
        assert os.path.getsize(out_path) > 0
        assert out_info["video_codec"] == "h264"

