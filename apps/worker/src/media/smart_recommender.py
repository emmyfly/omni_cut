import uuid
from typing import List, Dict, Any, Optional


class SmartRecommender:
    """
    Generates intelligent editing recommendations from video content understanding,
    scene boundaries, speech analysis, and acoustic silence intervals.
    All recommendations are advisory and require human confirmation.
    """

    @staticmethod
    def generate_recommendations(
        duration: float,
        silences: List[Dict[str, Any]],
        scenes: List[Dict[str, Any]],
        transcript: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Produces non-destructive editing recommendations based on media content insights.
        """
        recommendations: List[Dict[str, Any]] = []

        # 1. Silence Removal Recommendation
        significant_silences = [s for s in silences if s.get("duration", 0.0) >= 0.7]
        total_silence_dur = sum(s["duration"] for s in significant_silences)

        if significant_silences and total_silence_dur >= 1.0:
            recommendations.append({
                "id": f"rec_{uuid.uuid4().hex[:8]}",
                "type": "SILENCE_REMOVAL",
                "title": f"Remove {len(significant_silences)} Dead Air Pauses",
                "description": (
                    f"Detected {len(significant_silences)} awkward pauses totaling {total_silence_dur:.1f}s. "
                    "Cutting them will improve video rhythm and viewer retention."
                ),
                "estimated_time_saved": round(total_silence_dur, 2),
                "confidence": 0.92,
                "action": {
                    "action_type": "REMOVE_SILENCE",
                    "parameters": {
                        "noise_threshold_db": -32.0,
                        "min_silence_duration": 0.7,
                        "silence_intervals": significant_silences
                    }
                }
            })

        # 2. Short-Form Highlight Recommendation (e.g. 30s or 60s for TikTok/Reels)
        if duration > 40.0:
            # Pick the top active speech / scene window
            target_highlight_dur = 60.0 if duration >= 90.0 else 30.0
            recommendations.append({
                "id": f"rec_{uuid.uuid4().hex[:8]}",
                "type": "SHORT_FORM_HIGHLIGHT",
                "title": f"Create {int(target_highlight_dur)}s High-Engagement Highlight",
                "description": (
                    f"Transform this {duration:.1f}s video into an optimized {int(target_highlight_dur)}s "
                    "highlight tailored for Instagram Reels, TikTok, and YouTube Shorts."
                ),
                "estimated_time_saved": round(max(0.0, duration - target_highlight_dur), 2),
                "confidence": 0.88,
                "action": {
                    "action_type": "CREATE_HIGHLIGHT",
                    "parameters": {
                        "target_duration_sec": target_highlight_dur,
                        "reframe_vertical": True
                    }
                }
            })

        # 3. Pacing & Hook Optimization
        if len(scenes) >= 3:
            first_scene = scenes[0]
            if first_scene.get("duration", 0.0) > 7.0:
                recommendations.append({
                    "id": f"rec_{uuid.uuid4().hex[:8]}",
                    "type": "PACING_IMPROVEMENT",
                    "title": "Punchier Opening Hook",
                    "description": (
                        f"The opening scene runs for {first_scene['duration']:.1f}s. Trimming the initial "
                        "ramp-up will create a more engaging opening hook."
                    ),
                    "confidence": 0.85,
                    "action": {
                        "action_type": "REMOVE_INTERVAL",
                        "parameters": {
                            "start_sec": 0.0,
                            "end_sec": round(min(first_scene['duration'] - 3.0, 4.0), 1)
                        }
                    }
                })

        # 4. Multi-Speaker Caption Sync Recommendation
        words = transcript.get("words", [])
        speakers = transcript.get("speakers", [])
        if len(words) >= 5:
            recommendations.append({
                "id": f"rec_{uuid.uuid4().hex[:8]}",
                "type": "AI_CAPTIONS",
                "title": f"Generate Synchronized Captions ({len(speakers)} Speaker{'s' if len(speakers) > 1 else ''})",
                "description": (
                    f"Detected {len(words)} words across {len(speakers)} distinct speaker(s). "
                    "Burn in animated subtitle cards with speaker attribution."
                ),
                "confidence": 0.95,
                "action": {
                    "action_type": "ADD_CAPTION_TRACK",
                    "parameters": {
                        "distinguish_speakers": len(speakers) > 1,
                        "style_preset": "pop",
                        "position": "bottom"
                    }
                }
            })

        # 5. Scene Boundary Cut Suggestion
        if len(scenes) >= 2:
            recommendations.append({
                "id": f"rec_{uuid.uuid4().hex[:8]}",
                "type": "SCENE_BOUNDARY_CUTS",
                "title": f"Align Edits with {len(scenes)} Natural Scene Boundaries",
                "description": (
                    f"Identified {len(scenes)} visual scene changes. Aligning timeline cuts to visual transitions "
                    "prevents mid-action clip chopping."
                ),
                "confidence": 0.90,
                "action": {
                    "action_type": "ADD_TRANSITION",
                    "parameters": {
                        "transition_type": "crossfade",
                        "duration_seconds": 0.3
                    }
                }
            })

        return recommendations

