import copy
import uuid
from typing import Dict, Any, List, Optional
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, TrackType, Clip, CaptionCue, CaptionStyle,
    CanvasConfig, AspectRatio, Transition, TransitionType
)
from apps.worker.src.media.format_presets import FormatPresetManager


BUILT_IN_TEMPLATES: List[Dict[str, Any]] = [
    {
        "id": "tpl_small_biz_ad",
        "category": "small_business",
        "title": "Lagos Boutique & SME Promo",
        "description": "High-impact vertical video for local commerce, flash sales, and boutique advertising.",
        "recommended_aspect_ratio": "9:16",
        "recommended_duration_seconds": 15.0,
        "tags": ["business", "ecommerce", "promo", "fashion", "sale", "nigeria"],
        "brand_overrides_supported": True,
        "placeholders": [
            {
                "id": "slot_media_hero",
                "type": "video",
                "name": "Main Product / Storefront Showcase",
                "recommended_duration": 8.0,
                "description": "Visual of your product or store in action"
            },
            {
                "id": "slot_media_offer",
                "type": "video",
                "name": "Offer / Close-up Details",
                "recommended_duration": 7.0,
                "description": "Detail shot or customer interacting with product"
            },
            {
                "id": "slot_text_headline",
                "type": "text",
                "name": "Main Headline",
                "default_text": "Exclusive Collection Now Available!",
                "max_length": 60
            },
            {
                "id": "slot_text_cta",
                "type": "text",
                "name": "Call to Action",
                "default_text": "Order via WhatsApp: Fast Delivery Nationwide",
                "max_length": 60
            }
        ],
        "tracks_template": {
            "duration_seconds": 15.0,
            "canvas": {"width": 1080, "height": 1920, "fps": 30.0, "aspect_ratio": "9:16"},
            "tracks": [
                {
                    "id": "trk_video_1",
                    "name": "Video Track",
                    "type": "video",
                    "order": 0,
                    "clips": [
                        {
                            "id": "clip_biz_1",
                            "asset_id": "slot_media_hero",
                            "timeline_in": 0.0,
                            "timeline_out": 8.0,
                            "source_in": 0.0,
                            "source_out": 8.0,
                            "speed": 1.0,
                            "volume": 1.0,
                            "transition_out": {"id": "tr_1", "type": "crossfade", "duration_seconds": 0.5}
                        },
                        {
                            "id": "clip_biz_2",
                            "asset_id": "slot_media_offer",
                            "timeline_in": 8.0,
                            "timeline_out": 15.0,
                            "source_in": 0.0,
                            "source_out": 7.0,
                            "speed": 1.0,
                            "volume": 1.0
                        }
                    ]
                },
                {
                    "id": "trk_caption_1",
                    "name": "Text & Subtitles",
                    "type": "caption",
                    "order": 1,
                    "cues": [
                        {
                            "id": "cue_headline",
                            "start": 0.5,
                            "end": 7.5,
                            "text": "Exclusive Collection Now Available!",
                            "style": {
                                "font_family": "Montserrat",
                                "font_size": 48,
                                "color": "#FFD700",
                                "outline_color": "#000000",
                                "outline_width": 3.0,
                                "background_color": "rgba(0, 0, 0, 0.7)",
                                "position": "top",
                                "alignment": "center",
                                "safe_area": True
                            }
                        },
                        {
                            "id": "cue_cta",
                            "start": 8.5,
                            "end": 14.5,
                            "text": "Order via WhatsApp: Fast Delivery Nationwide",
                            "style": {
                                "font_family": "Montserrat",
                                "font_size": 44,
                                "color": "#008751",
                                "outline_color": "#FFFFFF",
                                "outline_width": 2.5,
                                "background_color": "rgba(0, 0, 0, 0.8)",
                                "position": "bottom",
                                "alignment": "center",
                                "safe_area": True
                            }
                        }
                    ]
                }
            ]
        }
    },
    {
        "id": "tpl_product_promo",
        "category": "product_promo",
        "title": "Square Product Spotlight",
        "description": "Optimized 1:1 square video for Instagram feed, showcasing features and benefits.",
        "recommended_aspect_ratio": "1:1",
        "recommended_duration_seconds": 15.0,
        "tags": ["product", "instagram", "square", "gadget", "showcase"],
        "brand_overrides_supported": True,
        "placeholders": [
            {
                "id": "slot_media_product",
                "type": "video",
                "name": "Product Demonstration Clip",
                "recommended_duration": 15.0,
                "description": "360 or hands-on demonstration of the item"
            },
            {
                "id": "slot_text_title",
                "type": "text",
                "name": "Product Name",
                "default_text": "Built for Everyday Durability",
                "max_length": 50
            },
            {
                "id": "slot_text_price",
                "type": "text",
                "name": "Price / Call to Action",
                "default_text": "Limited Stock • Free Shipping Across Nigeria",
                "max_length": 60
            }
        ],
        "tracks_template": {
            "duration_seconds": 15.0,
            "canvas": {"width": 1080, "height": 1080, "fps": 30.0, "aspect_ratio": "1:1"},
            "tracks": [
                {
                    "id": "trk_video_1",
                    "name": "Video",
                    "type": "video",
                    "order": 0,
                    "clips": [
                        {
                            "id": "clip_prod_1",
                            "asset_id": "slot_media_product",
                            "timeline_in": 0.0,
                            "timeline_out": 15.0,
                            "source_in": 0.0,
                            "source_out": 15.0,
                            "speed": 1.0,
                            "volume": 1.0
                        }
                    ]
                },
                {
                    "id": "trk_caption_1",
                    "name": "Product Overlays",
                    "type": "caption",
                    "order": 1,
                    "cues": [
                        {
                            "id": "cue_prod_title",
                            "start": 0.5,
                            "end": 7.0,
                            "text": "Built for Everyday Durability",
                            "style": {
                                "font_family": "Inter",
                                "font_size": 42,
                                "color": "#FFFFFF",
                                "outline_color": "#000000",
                                "outline_width": 2.0,
                                "position": "top",
                                "alignment": "center"
                            }
                        },
                        {
                            "id": "cue_prod_price",
                            "start": 7.5,
                            "end": 14.5,
                            "text": "Limited Stock • Free Shipping Across Nigeria",
                            "style": {
                                "font_family": "Inter",
                                "font_size": 38,
                                "color": "#FFD700",
                                "outline_color": "#000000",
                                "outline_width": 2.0,
                                "position": "bottom",
                                "alignment": "center"
                            }
                        }
                    ]
                }
            ]
        }
    },
    {
        "id": "tpl_events",
        "category": "events",
        "title": "Owambe & Event Highlight Reel",
        "description": "Celebratory, dynamic rhythm for weddings, concerts, birthdays and church conventions.",
        "recommended_aspect_ratio": "9:16",
        "recommended_duration_seconds": 20.0,
        "tags": ["owambe", "wedding", "events", "celebration", "recap", "party"],
        "brand_overrides_supported": True,
        "placeholders": [
            {
                "id": "slot_media_entry",
                "type": "video",
                "name": "Entrance / Atmosphere Shot",
                "recommended_duration": 10.0,
                "description": "Arrival, decor, or joyful opening"
            },
            {
                "id": "slot_media_dance",
                "type": "video",
                "name": "Celebration / Dancing Climax",
                "recommended_duration": 10.0,
                "description": "Key celebration, dance floor, or main toast"
            },
            {
                "id": "slot_text_event_name",
                "type": "text",
                "name": "Event Title",
                "default_text": "Celebrating Love & Joy #Forever2026",
                "max_length": 60
            }
        ],
        "tracks_template": {
            "duration_seconds": 20.0,
            "canvas": {"width": 1080, "height": 1920, "fps": 30.0, "aspect_ratio": "9:16"},
            "tracks": [
                {
                    "id": "trk_video_1",
                    "name": "Main Video",
                    "type": "video",
                    "order": 0,
                    "clips": [
                        {
                            "id": "clip_ev_1",
                            "asset_id": "slot_media_entry",
                            "timeline_in": 0.0,
                            "timeline_out": 10.0,
                            "source_in": 0.0,
                            "source_out": 10.0,
                            "speed": 1.0,
                            "volume": 1.0,
                            "transition_out": {"id": "tr_ev", "type": "crossfade", "duration_seconds": 0.8}
                        },
                        {
                            "id": "clip_ev_2",
                            "asset_id": "slot_media_dance",
                            "timeline_in": 10.0,
                            "timeline_out": 20.0,
                            "source_in": 0.0,
                            "source_out": 10.0,
                            "speed": 1.0,
                            "volume": 1.0
                        }
                    ]
                },
                {
                    "id": "trk_caption_1",
                    "name": "Event Captions",
                    "type": "caption",
                    "order": 1,
                    "cues": [
                        {
                            "id": "cue_event_name",
                            "start": 1.0,
                            "end": 19.0,
                            "text": "Celebrating Love & Joy #Forever2026",
                            "style": {
                                "font_family": "Playfair Display",
                                "font_size": 46,
                                "color": "#FFD700",
                                "outline_color": "#000000",
                                "outline_width": 3.0,
                                "position": "top",
                                "alignment": "center"
                            }
                        }
                    ]
                }
            ]
        }
    },
    {
        "id": "tpl_education",
        "category": "education",
        "title": "Educational Micro-Lesson & Tutorial",
        "description": "Clean 16:9 widescreen layout designed for lesson hooks, masterclasses, and tech explainers.",
        "recommended_aspect_ratio": "16:9",
        "recommended_duration_seconds": 25.0,
        "tags": ["education", "tutorial", "lesson", "tech", "youtube"],
        "brand_overrides_supported": True,
        "placeholders": [
            {
                "id": "slot_media_lesson",
                "type": "video",
                "name": "Teacher / Screen Demo Video",
                "recommended_duration": 25.0,
                "description": "Talking head educator or screen recording"
            },
            {
                "id": "slot_text_topic",
                "type": "text",
                "name": "Lesson Topic",
                "default_text": "3 Simple Rules to Level Up Your Content",
                "max_length": 70
            },
            {
                "id": "slot_text_summary",
                "type": "text",
                "name": "Takeaway Summary",
                "default_text": "Rule 1: Hook the viewer in the first 3 seconds",
                "max_length": 70
            }
        ],
        "tracks_template": {
            "duration_seconds": 25.0,
            "canvas": {"width": 1920, "height": 1080, "fps": 30.0, "aspect_ratio": "16:9"},
            "tracks": [
                {
                    "id": "trk_video_1",
                    "name": "Lesson Video",
                    "type": "video",
                    "order": 0,
                    "clips": [
                        {
                            "id": "clip_edu_1",
                            "asset_id": "slot_media_lesson",
                            "timeline_in": 0.0,
                            "timeline_out": 25.0,
                            "source_in": 0.0,
                            "source_out": 25.0,
                            "speed": 1.0,
                            "volume": 1.0
                        }
                    ]
                },
                {
                    "id": "trk_caption_1",
                    "name": "Key Points",
                    "type": "caption",
                    "order": 1,
                    "cues": [
                        {
                            "id": "cue_topic",
                            "start": 0.5,
                            "end": 10.0,
                            "text": "3 Simple Rules to Level Up Your Content",
                            "style": {
                                "font_family": "Inter",
                                "font_size": 40,
                                "color": "#FFFFFF",
                                "background_color": "rgba(0, 0, 0, 0.75)",
                                "position": "top",
                                "alignment": "left"
                            }
                        },
                        {
                            "id": "cue_summary",
                            "start": 10.5,
                            "end": 24.5,
                            "text": "Rule 1: Hook the viewer in the first 3 seconds",
                            "style": {
                                "font_family": "Inter",
                                "font_size": 38,
                                "color": "#008751",
                                "background_color": "rgba(255, 255, 255, 0.9)",
                                "outline_color": "#000000",
                                "outline_width": 1.0,
                                "position": "bottom",
                                "alignment": "center"
                            }
                        }
                    ]
                }
            ]
        }
    },
    {
        "id": "tpl_creator_intro",
        "category": "creator_intro",
        "title": "Creator Vlog Opener & Intro",
        "description": "Punchy opener establishing channel personality and asking viewers to subscribe.",
        "recommended_aspect_ratio": "16:9",
        "recommended_duration_seconds": 10.0,
        "tags": ["creator", "youtube", "intro", "vlog", "channel"],
        "brand_overrides_supported": True,
        "placeholders": [
            {
                "id": "slot_media_vlog",
                "type": "video",
                "name": "Creator Hook Footage",
                "recommended_duration": 10.0,
                "description": "Dynamic smile or exciting teaser moment"
            },
            {
                "id": "slot_text_channel",
                "type": "text",
                "name": "Channel or Creator Name",
                "default_text": "Welcome to African Tech Stories",
                "max_length": 50
            }
        ],
        "tracks_template": {
            "duration_seconds": 10.0,
            "canvas": {"width": 1920, "height": 1080, "fps": 30.0, "aspect_ratio": "16:9"},
            "tracks": [
                {
                    "id": "trk_video_1",
                    "name": "Video",
                    "type": "video",
                    "order": 0,
                    "clips": [
                        {
                            "id": "clip_intro_1",
                            "asset_id": "slot_media_vlog",
                            "timeline_in": 0.0,
                            "timeline_out": 10.0,
                            "source_in": 0.0,
                            "source_out": 10.0,
                            "speed": 1.0,
                            "volume": 1.0,
                            "transition_in": {"id": "tr_in", "type": "fade_in", "duration_seconds": 0.5}
                        }
                    ]
                },
                {
                    "id": "trk_caption_1",
                    "name": "Channel Title",
                    "type": "caption",
                    "order": 1,
                    "cues": [
                        {
                            "id": "cue_channel",
                            "start": 0.5,
                            "end": 9.5,
                            "text": "Welcome to African Tech Stories",
                            "style": {
                                "font_family": "Montserrat",
                                "font_size": 52,
                                "color": "#FFD700",
                                "outline_color": "#000000",
                                "outline_width": 3.0,
                                "position": "center",
                                "alignment": "center"
                            }
                        }
                    ]
                }
            ]
        }
    },
    {
        "id": "tpl_testimonials",
        "category": "testimonials",
        "title": "Customer Review & Social Proof",
        "description": "Authentic testimonial format showcasing real feedback and star ratings.",
        "recommended_aspect_ratio": "9:16",
        "recommended_duration_seconds": 15.0,
        "tags": ["testimonial", "review", "trust", "customer", "socialproof"],
        "brand_overrides_supported": True,
        "placeholders": [
            {
                "id": "slot_media_customer",
                "type": "video",
                "name": "Customer Review Video",
                "recommended_duration": 15.0,
                "description": "Customer talking about their experience"
            },
            {
                "id": "slot_text_quote",
                "type": "text",
                "name": "Key Quote",
                "default_text": "'The delivery was fast and the quality exceeded my expectations!'",
                "max_length": 80
            },
            {
                "id": "slot_text_author",
                "type": "text",
                "name": "Customer Name & City",
                "default_text": "— Tola A., Verified Buyer (Ibadan)",
                "max_length": 50
            }
        ],
        "tracks_template": {
            "duration_seconds": 15.0,
            "canvas": {"width": 1080, "height": 1920, "fps": 30.0, "aspect_ratio": "9:16"},
            "tracks": [
                {
                    "id": "trk_video_1",
                    "name": "Customer Video",
                    "type": "video",
                    "order": 0,
                    "clips": [
                        {
                            "id": "clip_test_1",
                            "asset_id": "slot_media_customer",
                            "timeline_in": 0.0,
                            "timeline_out": 15.0,
                            "source_in": 0.0,
                            "source_out": 15.0,
                            "speed": 1.0,
                            "volume": 1.0
                        }
                    ]
                },
                {
                    "id": "trk_caption_1",
                    "name": "Quote Overlay",
                    "type": "caption",
                    "order": 1,
                    "cues": [
                        {
                            "id": "cue_quote",
                            "start": 0.5,
                            "end": 9.0,
                            "text": "'The delivery was fast and the quality exceeded my expectations!'",
                            "style": {
                                "font_family": "Inter",
                                "font_size": 38,
                                "color": "#FFFFFF",
                                "outline_color": "#000000",
                                "outline_width": 2.0,
                                "position": "top",
                                "alignment": "center"
                            }
                        },
                        {
                            "id": "cue_author",
                            "start": 9.5,
                            "end": 14.5,
                            "text": "— Tola A., Verified Buyer (Ibadan)",
                            "style": {
                                "font_family": "Inter",
                                "font_size": 34,
                                "color": "#FFD700",
                                "outline_color": "#000000",
                                "outline_width": 2.0,
                                "position": "bottom",
                                "alignment": "center"
                            }
                        }
                    ]
                }
            ]
        }
    },
    {
        "id": "tpl_social_short",
        "category": "social_short",
        "title": "High-Energy Hook & Story (9:16)",
        "description": "Fast-paced TikTok / Reels structure: 3-second visual hook followed by story delivery.",
        "recommended_aspect_ratio": "9:16",
        "recommended_duration_seconds": 15.0,
        "tags": ["tiktok", "reels", "shorts", "hook", "viral", "fast"],
        "brand_overrides_supported": True,
        "placeholders": [
            {
                "id": "slot_media_hook",
                "type": "video",
                "name": "3-Second Hook Visual",
                "recommended_duration": 4.0,
                "description": "Attention-grabbing opening action"
            },
            {
                "id": "slot_media_story",
                "type": "video",
                "name": "Story / Payoff Clip",
                "recommended_duration": 11.0,
                "description": "Main story explanation and payoff"
            },
            {
                "id": "slot_text_hook",
                "type": "text",
                "name": "Hook Caption",
                "default_text": "Wait for the plot twist! 😲",
                "max_length": 50
            }
        ],
        "tracks_template": {
            "duration_seconds": 15.0,
            "canvas": {"width": 1080, "height": 1920, "fps": 30.0, "aspect_ratio": "9:16"},
            "tracks": [
                {
                    "id": "trk_video_1",
                    "name": "Hook Video",
                    "type": "video",
                    "order": 0,
                    "clips": [
                        {
                            "id": "clip_hook",
                            "asset_id": "slot_media_hook",
                            "timeline_in": 0.0,
                            "timeline_out": 4.0,
                            "source_in": 0.0,
                            "source_out": 4.0,
                            "speed": 1.0,
                            "volume": 1.0,
                            "transition_out": {"id": "tr_h", "type": "cut", "duration_seconds": 0.0}
                        },
                        {
                            "id": "clip_story",
                            "asset_id": "slot_media_story",
                            "timeline_in": 4.0,
                            "timeline_out": 15.0,
                            "source_in": 0.0,
                            "source_out": 11.0,
                            "speed": 1.0,
                            "volume": 1.0
                        }
                    ]
                },
                {
                    "id": "trk_caption_1",
                    "name": "Hook Text",
                    "type": "caption",
                    "order": 1,
                    "cues": [
                        {
                            "id": "cue_hook_txt",
                            "start": 0.2,
                            "end": 3.8,
                            "text": "Wait for the plot twist! 😲",
                            "style": {
                                "font_family": "Montserrat",
                                "font_size": 48,
                                "color": "#FFFF00",
                                "outline_color": "#000000",
                                "outline_width": 3.5,
                                "position": "center",
                                "alignment": "center"
                            }
                        }
                    ]
                }
            ]
        }
    }
]


class TemplateEngine:
    """
    Template compilation and customization engine.
    Converts template specifications into fully valid, non-destructive TimelineData instances.
    """

    @classmethod
    def get_built_in_templates(cls, category: Optional[str] = None) -> List[Dict[str, Any]]:
        if not category:
            return BUILT_IN_TEMPLATES
        cat = category.strip().lower()
        return [t for t in BUILT_IN_TEMPLATES if t["category"].lower() == cat]

    @classmethod
    def get_template_by_id(cls, template_id: str) -> Optional[Dict[str, Any]]:
        for t in BUILT_IN_TEMPLATES:
            if t["id"] == template_id:
                return t
        return None

    @classmethod
    def instantiate_template(
        cls,
        template_data: Dict[str, Any],
        media_replacements: Dict[str, str],
        text_replacements: Optional[Dict[str, str]] = None,
        brand_profile: Optional[Dict[str, Any]] = None,
        aspect_ratio_override: Optional[str] = None,
        asset_duration_map: Optional[Dict[str, float]] = None
    ) -> TimelineData:
        """
        Creates an executable, non-destructive TimelineData instance from a template definition.
        
        Args:
            template_data: Raw template definition dictionary.
            media_replacements: Mapping of {slot_id: user_asset_id}.
            text_replacements: Mapping of {slot_id: user_text}.
            brand_profile: Optional brand settings (colors, fonts, logo, intro/outro).
            aspect_ratio_override: Optional aspect ratio override ('9:16', '16:9', '1:1').
            asset_duration_map: Optional mapping of asset_id -> available source duration.
        """
        text_map = text_replacements or {}
        asset_durations = asset_duration_map or {}

        # 1. Clone base tracks template
        tracks_spec = copy.deepcopy(template_data.get("tracks_template", {}))
        timeline = TimelineData(**tracks_spec)

        # 2. Inject media replacements into clips
        for track in timeline.tracks:
            for clip in track.clips:
                if clip.asset_id in media_replacements:
                    new_asset_id = media_replacements[clip.asset_id]
                    clip.asset_id = new_asset_id
                    
                    # If we know the user asset's duration, clamp source bounds safely
                    avail_dur = asset_durations.get(new_asset_id)
                    if avail_dur:
                        desired_dur = clip.timeline_out - clip.timeline_in
                        if avail_dur < desired_dur:
                            # Clamp to available duration
                            clip.source_in = 0.0
                            clip.source_out = avail_dur
                            clip.timeline_out = clip.timeline_in + avail_dur

        # 3. Inject text replacements into cues
        # Also check placeholder matching
        placeholder_text_keys = {}
        for p in template_data.get("placeholders", []):
            if p.get("type") == "text":
                placeholder_text_keys[p["id"]] = p.get("default_text", "")

        for track in timeline.tracks:
            if track.cues:
                for cue in track.cues:
                    # Match either cue.id directly or placeholder slot_id
                    if cue.id in text_map:
                        cue.text = text_map[cue.id]
                    else:
                        for slot_id, user_val in text_map.items():
                            default_txt = placeholder_text_keys.get(slot_id)
                            if default_txt and cue.text.strip() == default_txt.strip():
                                cue.text = user_val

        # 4. Apply Brand Profile Overrides if provided
        if brand_profile:
            font = brand_profile.get("font_family")
            primary_col = brand_profile.get("primary_color")
            accent_col = brand_profile.get("accent_color")

            for track in timeline.tracks:
                if track.cues:
                    for cue in track.cues:
                        curr_style = cue.style or CaptionStyle()
                        style_dict = curr_style.model_dump()
                        if font:
                            style_dict["font_family"] = font
                        if primary_col:
                            style_dict["color"] = primary_col
                        if accent_col:
                            style_dict["highlight_color"] = accent_col
                        cue.style = CaptionStyle(**style_dict)

            # Intro Asset: Prepend intro clip if provided
            intro_asset_id = brand_profile.get("intro_asset_id")
            if intro_asset_id:
                intro_dur = min(5.0, asset_durations.get(intro_asset_id, 3.0))
                # Shift all existing clips by intro_dur
                for track in timeline.tracks:
                    for clip in track.clips:
                        clip.timeline_in += intro_dur
                        clip.timeline_out += intro_dur
                    if track.cues:
                        for cue in track.cues:
                            cue.start += intro_dur
                            cue.end += intro_dur

                # Add intro clip to first video track
                v_track = next((t for t in timeline.tracks if t.type == TrackType.VIDEO), None)
                if v_track:
                    intro_clip = Clip(
                        id=f"clip_intro_{uuid.uuid4().hex[:6]}",
                        asset_id=intro_asset_id,
                        timeline_in=0.0,
                        timeline_out=intro_dur,
                        source_in=0.0,
                        source_out=intro_dur,
                        speed=1.0,
                        volume=1.0,
                        transition_out=Transition(id="tr_intro", type=TransitionType.CROSSFADE, duration_seconds=0.5)
                    )
                    v_track.clips.insert(0, intro_clip)

            # Outro Asset: Append outro clip if provided
            outro_asset_id = brand_profile.get("outro_asset_id")
            if outro_asset_id:
                curr_max = max((c.timeline_out for t in timeline.tracks for c in t.clips), default=15.0)
                outro_dur = min(5.0, asset_durations.get(outro_asset_id, 3.0))
                v_track = next((t for t in timeline.tracks if t.type == TrackType.VIDEO), None)
                if v_track:
                    outro_clip = Clip(
                        id=f"clip_outro_{uuid.uuid4().hex[:6]}",
                        asset_id=outro_asset_id,
                        timeline_in=curr_max,
                        timeline_out=curr_max + outro_dur,
                        source_in=0.0,
                        source_out=outro_dur,
                        speed=1.0,
                        volume=1.0,
                        transition_in=Transition(id="tr_outro", type=TransitionType.CROSSFADE, duration_seconds=0.5)
                    )
                    v_track.clips.append(outro_clip)

        # 5. Aspect Ratio Override
        if aspect_ratio_override:
            timeline, _ = FormatPresetManager.apply_format_preset(timeline, aspect_ratio_override)

        # 6. Recalculate max duration
        max_time = 0.0
        for track in timeline.tracks:
            for c in track.clips:
                if c.timeline_out > max_time:
                    max_time = c.timeline_out
            for cue in (track.cues or []):
                if cue.end > max_time:
                    max_time = cue.end
        timeline.duration_seconds = max(1.0, round(max_time, 2))

        return timeline

