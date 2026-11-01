import re
import uuid
from typing import Dict, Any, List
from apps.api.src.ai.base_provider import BaseLLMProvider


class MockLLMProvider(BaseLLMProvider):
    """
    Deterministic mock provider for testing and offline environments.
    Translates natural language instructions into validated JSON edit actions.
    Supports ambiguity detection, follow-up revisions, and parameter extraction.
    """

    async def generate_edit_plan(
        self,
        user_prompt: str,
        timeline_data: Dict[str, Any],
        assets: List[Dict[str, Any]],
        project_context: Dict[str, Any]
    ) -> Dict[str, Any]:
        prompt_lower = user_prompt.lower().strip()
        actions: List[Dict[str, Any]] = []
        duration = float(timeline_data.get("duration_seconds", 30.0))
        est_duration_delta = 0.0
        affected_tracks: List[str] = []

        # 0. Ambiguity / Vague instruction check
        ambiguous_phrases = [
            "make it better", "edit", "do something", "fix it", "make it good", "cut it",
            "edit video", "something cool", "improve", "help me", "do magic"
        ]
        has_keywords = any(k in prompt_lower for k in [
            "mute", "cut", "trim", "resize", "reframe", "ratio", "9:16", "16:9", "1:1",
            "caption", "subtitle", "sound", "audio", "noise", "silence", "highlight",
            "first", "remove", "promo", "promotional", "pause", "pauses", "speaker", "speakers",
            "opening", "important", "hook", "engaging"
        ])

        if prompt_lower in ambiguous_phrases or (not has_keywords and len(prompt_lower.split()) <= 3):
            return {
                "id": str(uuid.uuid4()),
                "project_id": project_context.get("project_id", ""),
                "user_prompt": user_prompt,
                "summary": "Ambiguous instruction: clarification needed.",
                "actions": [],
                "needs_clarification": True,
                "clarification_question": "Could you please specify what kind of edit you would like? For example: 'Remove the first 10 seconds', 'Create a 30-second highlight', 'Mute the original audio', or 'Resize this video to 9:16'.",
                "estimated_duration_delta": 0.0,
                "affected_tracks": [],
                "parent_plan_id": project_context.get("parent_plan_id")
            }

        # 1. "Remove the first X seconds" / "Trim intro" / "Engaging opening"
        trim_first_match = re.search(r"(?:remove|cut|trim)\s+(?:the\s+)?first\s+(\d+(?:\.\d+)?)\s*(?:s|sec|seconds)?", prompt_lower)
        if trim_first_match:
            cut_duration = float(trim_first_match.group(1))
            actions.append({
                "action_type": "REMOVE_INTERVAL",
                "description": f"Remove the first {cut_duration:.1f}s from the beginning",
                "parameters": {
                    "start_sec": 0.0,
                    "end_sec": cut_duration
                }
            })
            est_duration_delta -= cut_duration
            affected_tracks.extend(["video", "audio"])
        elif any(w in prompt_lower for w in ["engaging opening", "better opening", "hook opening"]):
            actions.append({
                "action_type": "REMOVE_INTERVAL",
                "description": "Trim 3.0s intro for a punchier, more engaging opening hook",
                "parameters": {
                    "start_sec": 0.0,
                    "end_sec": 3.0
                }
            })
            actions.append({
                "action_type": "ADD_TRANSITION",
                "description": "Add smooth fade-in transition on opening",
                "parameters": {
                    "transition_type": "fade_in",
                    "duration_seconds": 0.5
                }
            })
            est_duration_delta -= 3.0
            affected_tracks.extend(["video", "audio"])
        elif any(w in prompt_lower for w in ["trim intro", "remove intro"]):
            cut_duration = 5.0 if "5" in prompt_lower else 3.0
            actions.append({
                "action_type": "REMOVE_INTERVAL",
                "description": f"Trim {cut_duration:.1f}s from the beginning of video",
                "parameters": {
                    "start_sec": 0.0,
                    "end_sec": cut_duration
                }
            })
            est_duration_delta -= cut_duration
            affected_tracks.extend(["video", "audio"])

        # 2. "Short promotional edit" / Promo
        if any(w in prompt_lower for w in ["promotional edit", "promo edit", "promotional", "promo"]):
            target_dur = 30.0
            actions.append({
                "action_type": "CREATE_HIGHLIGHT",
                "description": "Create a 30s punchy promotional edit from key moments",
                "parameters": {
                    "target_duration_sec": target_dur
                }
            })
            actions.append({
                "action_type": "APPLY_ASPECT_RATIO",
                "description": "Format for social promo in 9:16 vertical (1080x1920)",
                "parameters": {
                    "aspect_ratio": "9:16",
                    "width": 1080,
                    "height": 1920
                }
            })
            actions.append({
                "action_type": "ADD_CAPTION_TRACK",
                "description": "Add energetic pop captions for promotional engagement",
                "parameters": {
                    "style_preset": "pop",
                    "position": "bottom"
                }
            })
            if duration > target_dur:
                est_duration_delta -= (duration - target_dur)
            affected_tracks.extend(["video", "audio", "caption"])

        # 3. "Create a X-second highlight" / "Find important moments" / "Highlight"
        elif "highlight" in prompt_lower or "important moments" in prompt_lower:
            highlight_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|sec|second)?\s*highlight", prompt_lower)
            target_dur = float(highlight_match.group(1)) if highlight_match else (60.0 if "60" in prompt_lower else 30.0)
            actions.append({
                "action_type": "CREATE_HIGHLIGHT",
                "description": f"Find important moments and create a {target_dur:.0f}-second highlight",
                "parameters": {
                    "target_duration_sec": target_dur
                }
            })
            if duration > target_dur:
                est_duration_delta -= (duration - target_dur)
            affected_tracks.extend(["video", "audio"])

        # 3. "Mute the original audio" / "Mute audio"
        if any(w in prompt_lower for w in ["mute", "silence audio", "remove audio", "turn off sound", "no sound"]):
            actions.append({
                "action_type": "MUTE_AUDIO",
                "description": "Mute the original audio track",
                "parameters": {
                    "muted": True,
                    "track_type": "audio"
                }
            })
            affected_tracks.append("audio")

        # 4. "Resize this video to 9:16" / Aspect ratio presets
        if "9:16" in prompt_lower or any(w in prompt_lower for w in ["tiktok", "reel", "shorts", "vertical"]):
            actions.append({
                "action_type": "APPLY_ASPECT_RATIO",
                "description": "Resize video to 9:16 vertical (1080x1920)",
                "parameters": {
                    "aspect_ratio": "9:16",
                    "width": 1080,
                    "height": 1920
                }
            })
        elif "1:1" in prompt_lower or any(w in prompt_lower for w in ["square", "instagram post"]):
            actions.append({
                "action_type": "APPLY_ASPECT_RATIO",
                "description": "Resize video to 1:1 square (1080x1080)",
                "parameters": {
                    "aspect_ratio": "1:1",
                    "width": 1080,
                    "height": 1080
                }
            })
        elif "16:9" in prompt_lower or any(w in prompt_lower for w in ["horizontal", "youtube", "widescreen"]):
            actions.append({
                "action_type": "APPLY_ASPECT_RATIO",
                "description": "Resize video to 16:9 widescreen (1920x1080)",
                "parameters": {
                    "aspect_ratio": "16:9",
                    "width": 1920,
                    "height": 1080
                }
            })

        # 5. Silence removal / Long pauses
        if any(w in prompt_lower for w in ["silence", "quiet", "pause", "pauses", "dead air"]):
            preserve_natural = any(w in prompt_lower for w in ["natural speech", "natural", "preserve"])
            min_silence = 0.8 if preserve_natural else 0.6
            desc = "Remove long pauses while preserving natural speech rhythm" if preserve_natural else f"Automatically detect and cut silences longer than {min_silence}s"
            actions.append({
                "action_type": "REMOVE_SILENCE",
                "description": desc,
                "parameters": {
                    "noise_threshold_db": -32.0,
                    "min_silence_duration": min_silence,
                    "preserve_natural_speech": preserve_natural
                }
            })
            est_duration_delta -= min(duration * 0.15, 6.0)
            affected_tracks.extend(["video", "audio"])

        # 6. Captions & Speaker Diarization
        if any(w in prompt_lower for w in ["caption", "subtitle", "transcribe", "transcript", "words", "speaker", "speakers"]):
            distinguish_spk = any(w in prompt_lower for w in ["speaker", "speakers", "distinguish", "diariz"])
            desc = "Generate timestamped captions with speaker attribution" if distinguish_spk else "Generate animated captions synced to speech"
            actions.append({
                "action_type": "ADD_CAPTION_TRACK",
                "description": desc,
                "parameters": {
                    "distinguish_speakers": distinguish_spk,
                    "style_preset": "pop",
                    "position": "bottom",
                    "font_size": 44,
                    "highlight_color": "#FFD700"
                }
            })
            affected_tracks.append("caption")

        # 7. Audio enhancement
        if any(w in prompt_lower for w in ["enhance audio", "clear voice", "loudness", "clarity", "boost volume", "boost audio", "boost"]):
            actions.append({
                "action_type": "ENHANCE_AUDIO",
                "description": "Normalize master loudness to broadcast standards (-16 LUFS)",
                "parameters": {
                    "target_lufs": -16.0,
                    "highpass_hz": 80.0
                }
            })
            affected_tracks.append("audio")

        # 8. Follow-up revision: if parent_actions exists, incorporate prior plan actions
        if project_context.get("parent_actions"):
            prior_actions = project_context["parent_actions"]
            existing_types = {a["action_type"] for a in actions}
            for prior in prior_actions:
                if prior.get("action_type") not in existing_types:
                    actions.append(prior)
                    affected_tracks.extend(prior.get("affected_tracks", []))

        # Default fallback if empty
        if not actions:
            actions = [
                {
                    "action_type": "REMOVE_SILENCE",
                    "description": "Auto-trim unnatural pauses and dead air",
                    "parameters": {"noise_threshold_db": -32.0, "min_silence_duration": 0.7}
                },
                {
                    "action_type": "ADD_CAPTION_TRACK",
                    "description": "Generate modern styled captions synced to dialogue",
                    "parameters": {"style_preset": "pop", "position": "bottom"}
                }
            ]
            est_duration_delta = -min(duration * 0.1, 4.0)
            affected_tracks = ["video", "audio", "caption"]

        summary = f"Plan compiled for '{user_prompt[:80]}': {len(actions)} actions queued."

        return {
            "id": str(uuid.uuid4()),
            "project_id": project_context.get("project_id", ""),
            "user_prompt": user_prompt,
            "summary": summary,
            "actions": actions,
            "estimated_duration_delta": round(est_duration_delta, 2),
            "affected_tracks": list(set(affected_tracks)),
            "needs_clarification": False,
            "clarification_question": None,
            "parent_plan_id": project_context.get("parent_plan_id")
        }
