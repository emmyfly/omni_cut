import copy
from typing import Dict, Any, Tuple, List
from packages.timeline_spec.src.timeline_schema import TimelineData, AspectRatio, CanvasConfig


SOCIAL_MEDIA_PRESETS: Dict[str, Dict[str, Any]] = {
    "9:16": {
        "aspect_ratio": AspectRatio.VERTICAL_9_16,
        "width": 1080,
        "height": 1920,
        "name": "TikTok / Reels / Shorts",
        "description": "Vertical 9:16 optimized for mobile feeds (1080x1920)",
        "platform": "TikTok, Instagram Reels, YouTube Shorts",
        "max_recommended_duration_sec": 60.0
    },
    "1:1": {
        "aspect_ratio": AspectRatio.SQUARE_1_1,
        "width": 1080,
        "height": 1080,
        "name": "Instagram Square Post",
        "description": "Square 1:1 format for Instagram grid and Facebook feed",
        "platform": "Instagram, Facebook",
        "max_recommended_duration_sec": 60.0
    },
    "16:9": {
        "aspect_ratio": AspectRatio.HORIZONTAL_16_9,
        "width": 1920,
        "height": 1080,
        "name": "YouTube Widescreen",
        "description": "Standard 16:9 Full HD widescreen for desktop and YouTube",
        "platform": "YouTube, Vimeo, Web",
        "max_recommended_duration_sec": 3600.0
    },
    "4:5": {
        "aspect_ratio": AspectRatio.PORTRAIT_4_5,
        "width": 1080,
        "height": 1350,
        "name": "Instagram Portrait",
        "description": "Vertical 4:5 portrait post maximizing mobile feed real estate",
        "platform": "Instagram Feed",
        "max_recommended_duration_sec": 60.0
    },
    "whatsapp_status_9_16": {
        "aspect_ratio": AspectRatio.VERTICAL_9_16,
        "width": 720,
        "height": 1280,
        "name": "WhatsApp Status",
        "description": "Lightweight 9:16 format (720x1280) optimized for fast African mobile bandwidth",
        "platform": "WhatsApp Status",
        "max_recommended_duration_sec": 30.0
    },
    "twitter_landscape_16_9": {
        "aspect_ratio": AspectRatio.HORIZONTAL_16_9,
        "width": 1280,
        "height": 720,
        "name": "X / Twitter Video",
        "description": "720p 16:9 landscape video optimized for quick mobile loading on X",
        "platform": "X (Twitter)",
        "max_recommended_duration_sec": 140.0
    }
}


class FormatPresetManager:
    @staticmethod
    def get_preset(preset_key: str) -> Dict[str, Any]:
        key = preset_key.strip()
        if key not in SOCIAL_MEDIA_PRESETS:
            # Fallback
            return SOCIAL_MEDIA_PRESETS["16:9"]
        return SOCIAL_MEDIA_PRESETS[key]

    @staticmethod
    def list_presets() -> List[Dict[str, Any]]:
        return [
            {
                "key": key,
                **val,
                "aspect_ratio": val["aspect_ratio"].value
            }
            for key, val in SOCIAL_MEDIA_PRESETS.items()
        ]

    @staticmethod
    def apply_format_preset(timeline: TimelineData, preset_key: str) -> Tuple[TimelineData, Dict[str, Any]]:
        preset = FormatPresetManager.get_preset(preset_key)
        new_tl = copy.deepcopy(timeline)
        new_tl.canvas.aspect_ratio = preset["aspect_ratio"]
        new_tl.canvas.width = preset["width"]
        new_tl.canvas.height = preset["height"]

        info = {
            "preset_key": preset_key,
            "name": preset["name"],
            "dimensions": f"{preset['width']}x{preset['height']}",
            "aspect_ratio": preset["aspect_ratio"].value,
            "platform": preset.get("platform", "Social Media"),
            "max_recommended_duration_sec": preset.get("max_recommended_duration_sec", 60.0)
        }
        return new_tl, info
