import copy
import uuid
import logging
import re
from typing import Dict, Any, List, Optional
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, Clip, CaptionCue, CaptionStyle, TrackType,
    AspectRatio, EditAction, EditActionType, ProposedEditPlan,
    Transition, TransitionType
)
from apps.worker.src.media.timeline_ops import TimelineOperations
from apps.api.src.core.config import settings

logger = logging.getLogger(__name__)

# Disallowed malicious patterns for parameter values
SUSPICIOUS_CMD_PATTERN = re.compile(
    r"(?:__import__|eval|exec|subprocess|system|os\.|shlex|chmod|wget|curl|bash|powershell|rm\s+-rf)",
    re.IGNORECASE
)


class EditPlanCompiler:
    """
    Validates, bounds-checks, and applies natural-language edit plans to timelines.
    Enforces non-destructive operations, valid time ranges, and guards against
    malicious/untrusted AI output.
    """

    @classmethod
    def validate_plan(
        cls,
        raw_plan: Dict[str, Any],
        timeline: TimelineData
    ) -> ProposedEditPlan:
        """
        Validates LLM-generated plan dictionary against schema and timeline constraints.
        Normalizes any out-of-bounds timestamps and rejects malicious or contradictory commands.
        """
        needs_clarification = bool(raw_plan.get("needs_clarification", False))
        clarification_question = raw_plan.get("clarification_question")

        raw_actions = raw_plan.get("actions", [])
        if not isinstance(raw_actions, list):
            raw_actions = []

        validated_actions: List[EditAction] = []
        validation_warnings: List[str] = []
        duration = float(timeline.duration_seconds or 0.0)

        # If provider asked for clarification or instructions were completely ambiguous
        if needs_clarification:
            return ProposedEditPlan(
                id=raw_plan.get("id") or str(uuid.uuid4()),
                project_id=raw_plan.get("project_id", ""),
                user_prompt=raw_plan.get("user_prompt", ""),
                summary=raw_plan.get("summary", "Clarification needed"),
                actions=[],
                estimated_duration_delta=0.0,
                affected_tracks=[],
                needs_clarification=True,
                clarification_question=clarification_question or "Could you clarify what video edits you'd like to perform?",
                parent_plan_id=raw_plan.get("parent_plan_id"),
                validation_warnings=validation_warnings
            )

        for item in raw_actions:
            if not isinstance(item, dict):
                continue

            action_type_str = item.get("action_type")
            try:
                action_type = EditActionType(action_type_str)
            except (ValueError, KeyError):
                msg = f"Skipping unrecognized or unsupported action type: {action_type_str}"
                logger.warning(msg)
                validation_warnings.append(msg)
                continue

            params = item.get("parameters", {})
            if not isinstance(params, dict):
                params = {}

            # Plans may not contain edits that would be built on invented data.
            if not settings.ALLOW_PLACEHOLDER_AI:
                if action_type == EditActionType.REMOVE_SILENCE:
                    validation_warnings.append(
                        "Silence removal is not available in AI plans yet (it needs audio analysis). "
                        "Use the Remove Silence tool instead."
                    )
                    continue
                if action_type == EditActionType.ADD_CAPTION_TRACK:
                    validation_warnings.append(
                        "Captions cannot be generated from speech yet: an empty caption track will be added. "
                        "Add your own text or import an SRT/VTT file."
                    )

            # Security sanitization: reject any shell command / code injection attempts
            is_malicious = False
            for k, v in list(params.items()):
                if isinstance(v, str) and SUSPICIOUS_CMD_PATTERN.search(v):
                    msg = f"Rejected parameter '{k}' containing suspicious command pattern: {v}"
                    logger.error(msg)
                    validation_warnings.append(msg)
                    is_malicious = True
                    break
            if is_malicious:
                continue

            # Bounds-check REMOVE_INTERVAL
            if action_type == EditActionType.REMOVE_INTERVAL:
                try:
                    start_sec = float(params.get("start_sec", 0.0))
                    end_sec = float(params.get("end_sec", 0.0))
                except (ValueError, TypeError):
                    validation_warnings.append("Invalid non-numeric timestamps for REMOVE_INTERVAL")
                    continue

                if start_sec < 0.0:
                    validation_warnings.append(f"Clamped negative start timestamp ({start_sec}s) to 0.0s")
                    start_sec = 0.0

                if duration > 0 and start_sec >= duration:
                    validation_warnings.append(
                        f"Cannot cut from {start_sec}s because it exceeds the video duration ({duration}s)"
                    )
                    continue

                if end_sec <= start_sec:
                    validation_warnings.append(
                        f"Invalid cut interval: end timestamp ({end_sec}s) must be greater than start ({start_sec}s)"
                    )
                    continue

                if duration > 0 and end_sec > duration:
                    validation_warnings.append(
                        f"Clamped end cut timestamp from {end_sec}s to video duration ({duration}s)"
                    )
                    end_sec = duration

                params["start_sec"] = round(start_sec, 2)
                params["end_sec"] = round(end_sec, 2)

            # Bounds-check CREATE_HIGHLIGHT
            elif action_type == EditActionType.CREATE_HIGHLIGHT:
                target_dur = float(params.get("target_duration_sec", 30.0))
                if target_dur <= 0.0:
                    validation_warnings.append(f"Invalid non-positive highlight duration: {target_dur}s")
                    continue
                if duration > 0 and target_dur > duration:
                    target_dur = duration
                params["target_duration_sec"] = round(target_dur, 2)

            # Bounds-check MUTE_AUDIO
            elif action_type == EditActionType.MUTE_AUDIO:
                params["muted"] = bool(params.get("muted", True))
                params["track_type"] = str(params.get("track_type", "audio"))

            # Bounds-check REMOVE_SILENCE
            elif action_type == EditActionType.REMOVE_SILENCE:
                thresh = float(params.get("noise_threshold_db", -32.0))
                params["noise_threshold_db"] = max(-60.0, min(-10.0, thresh))
                min_dur = float(params.get("min_silence_duration", 0.6))
                params["min_silence_duration"] = max(0.2, min(5.0, min_dur))

            # Validate APPLY_ASPECT_RATIO
            elif action_type == EditActionType.APPLY_ASPECT_RATIO:
                ratio_str = params.get("aspect_ratio", "16:9")
                try:
                    params["aspect_ratio"] = AspectRatio(ratio_str).value
                except ValueError:
                    validation_warnings.append(f"Unsupported aspect ratio '{ratio_str}'; defaulting to 16:9")
                    params["aspect_ratio"] = AspectRatio.HORIZONTAL_16_9.value

                if params["aspect_ratio"] == "9:16":
                    params.setdefault("width", 1080)
                    params.setdefault("height", 1920)
                elif params["aspect_ratio"] == "1:1":
                    params.setdefault("width", 1080)
                    params.setdefault("height", 1080)
                elif params["aspect_ratio"] == "4:5":
                    params.setdefault("width", 1080)
                    params.setdefault("height", 1350)
                else:
                    params.setdefault("width", 1920)
                    params.setdefault("height", 1080)

            # Validate ADD_TRANSITION (Architectural readiness for multi-track transitions)
            elif action_type == EditActionType.ADD_TRANSITION:
                raw_type = str(params.get("type", "crossfade")).lower()
                try:
                    trans_type = TransitionType(raw_type).value
                except ValueError:
                    validation_warnings.append(f"Unsupported transition '{raw_type}'; defaulted to 'crossfade'")
                    trans_type = TransitionType.CROSSFADE.value
                params["type"] = trans_type
                try:
                    dur = float(params.get("duration_seconds", 0.5))
                    params["duration_seconds"] = max(0.1, min(dur, 5.0))
                except (ValueError, TypeError):
                    params["duration_seconds"] = 0.5
                validation_warnings.append(
                    f"Architectural readiness: Transition '{trans_type}' ({params['duration_seconds']}s) registered on timeline schema. "
                    "Note: active visual rendering of multi-track transitions is deferred to the upcoming transition rendering phase."
                )

            validated_actions.append(
                EditAction(
                    action_type=action_type,
                    description=item.get("description", str(action_type.value)),
                    parameters=params
                )
            )

        summary = raw_plan.get("summary", "Compiled video edit plan")
        if not validated_actions and not needs_clarification:
            needs_clarification = True
            clarification_question = (
                "The instruction could not be mapped to valid editing operations. "
                "Could you please specify: e.g. 'Remove first 10s', 'Mute audio', 'Resize to 9:16'?"
            )

        return ProposedEditPlan(
            id=raw_plan.get("id") or str(uuid.uuid4()),
            project_id=raw_plan.get("project_id", ""),
            user_prompt=raw_plan.get("user_prompt", ""),
            summary=summary,
            actions=validated_actions,
            estimated_duration_delta=float(raw_plan.get("estimated_duration_delta", 0.0)),
            affected_tracks=raw_plan.get("affected_tracks", []),
            needs_clarification=needs_clarification,
            clarification_question=clarification_question,
            parent_plan_id=raw_plan.get("parent_plan_id"),
            validation_warnings=validation_warnings
        )

    @classmethod
    def apply_plan(
        cls,
        plan: ProposedEditPlan,
        timeline: TimelineData
    ) -> TimelineData:
        """
        Applies each action in the ProposedEditPlan sequentially to a clone of the timeline,
        producing a new version without modifying the original.
        """
        new_tl = copy.deepcopy(timeline)

        for action in plan.actions:
            if action.action_type == EditActionType.APPLY_ASPECT_RATIO:
                cls._apply_aspect_ratio(new_tl, action.parameters)

            elif action.action_type == EditActionType.REMOVE_INTERVAL:
                cls._apply_remove_interval(new_tl, action.parameters)

            elif action.action_type == EditActionType.CREATE_HIGHLIGHT:
                cls._apply_create_highlight(new_tl, action.parameters)

            elif action.action_type == EditActionType.MUTE_AUDIO:
                cls._apply_mute_audio(new_tl, action.parameters)

            elif action.action_type == EditActionType.ADD_CAPTION_TRACK:
                cls._apply_add_caption_track(new_tl, action.parameters)

            elif action.action_type == EditActionType.ENHANCE_AUDIO:
                cls._apply_enhance_audio(new_tl, action.parameters)

            elif action.action_type == EditActionType.REMOVE_SILENCE:
                cls._apply_remove_silence(new_tl, action.parameters)

            elif action.action_type == EditActionType.ADD_TRANSITION:
                cls._apply_add_transition(new_tl, action.parameters)

        # Recalculate duration
        cls._recalculate_duration(new_tl)
        return new_tl

    @classmethod
    def _apply_aspect_ratio(cls, timeline: TimelineData, params: Dict[str, Any]):
        ratio = params.get("aspect_ratio", "16:9")
        timeline.canvas.aspect_ratio = AspectRatio(ratio)
        timeline.canvas.width = int(params.get("width", 1920))
        timeline.canvas.height = int(params.get("height", 1080))

    @classmethod
    def _apply_mute_audio(cls, timeline: TimelineData, params: Dict[str, Any]):
        muted = bool(params.get("muted", True))
        for track in timeline.tracks:
            if track.type in [TrackType.AUDIO, TrackType.VIDEO]:
                track.muted = muted
                for clip in track.clips:
                    if muted:
                        clip.volume = 0.0

    @classmethod
    def _apply_create_highlight(cls, timeline: TimelineData, params: Dict[str, Any]):
        target_dur = float(params.get("target_duration_sec", 30.0))
        if timeline.duration_seconds > target_dur:
            cls._apply_remove_interval(
                timeline, 
                {"start_sec": target_dur, "end_sec": timeline.duration_seconds}
            )

    @classmethod
    def _apply_remove_interval(cls, timeline: TimelineData, params: Dict[str, Any]):
        start_sec = float(params.get("start_sec", 0.0))
        end_sec = float(params.get("end_sec", 0.0))
        interval_len = end_sec - start_sec
        if interval_len <= 0:
            return

        for track in timeline.tracks:
            if track.type not in [TrackType.VIDEO, TrackType.AUDIO]:
                continue
            new_clips: List[Clip] = []
            for clip in track.clips:
                # 1. Clip completely before cut
                if clip.timeline_out <= start_sec:
                    new_clips.append(clip)
                # 2. Clip completely after cut -> shift backward
                elif clip.timeline_in >= end_sec:
                    clip.timeline_in = round(clip.timeline_in - interval_len, 3)
                    clip.timeline_out = round(clip.timeline_out - interval_len, 3)
                    new_clips.append(clip)
                # 3. Clip overlaps interval
                else:
                    # Keep part before start_sec if any
                    if clip.timeline_in < start_sec:
                        keep_dur = start_sec - clip.timeline_in
                        left_clip = copy.deepcopy(clip)
                        left_clip.timeline_out = start_sec
                        left_clip.source_out = round(clip.source_in + (keep_dur * clip.speed), 3)
                        new_clips.append(left_clip)

                    # Keep part after end_sec if any
                    if clip.timeline_out > end_sec:
                        keep_dur = clip.timeline_out - end_sec
                        right_clip = copy.deepcopy(clip)
                        right_clip.id = f"clip_{uuid.uuid4().hex[:8]}"
                        right_clip.timeline_in = start_sec
                        right_clip.timeline_out = round(start_sec + keep_dur, 3)
                        skip_src = (end_sec - clip.timeline_in) * clip.speed
                        right_clip.source_in = round(clip.source_in + skip_src, 3)
                        new_clips.append(right_clip)
            track.clips = new_clips

    @classmethod
    def _apply_add_caption_track(cls, timeline: TimelineData, params: Dict[str, Any]):
        caption_track = next((t for t in timeline.tracks if t.type == TrackType.CAPTION), None)
        if not caption_track:
            caption_track = Track(
                id=f"track_captions_{uuid.uuid4().hex[:6]}",
                name="AI Subtitles",
                type=TrackType.CAPTION,
                order=len(timeline.tracks),
                clips=[],
                cues=[]
            )
            timeline.tracks.append(caption_track)

        preset = params.get("style_preset", "pop")
        style = CaptionStyle(
            font_family="Inter",
            font_size=params.get("font_size", 42),
            color="#FFFFFF",
            highlight_color="#FFD700",
            position=params.get("position", "bottom"),
            animation=preset if preset in ["none", "pop", "typewriter", "karaoke"] else "pop"
        )

        media_dur = max(
            [c.timeline_out for t in timeline.tracks if t.type in [TrackType.VIDEO, TrackType.AUDIO] for c in t.clips] or [timeline.duration_seconds or 10.0]
        )
        duration = min(timeline.duration_seconds or 10.0, media_dur)

        if not caption_track.cues and settings.ALLOW_PLACEHOLDER_AI:
            distinguish = bool(params.get("distinguish_speakers", False))
            sample_phrases = [
                ("Welcome to OmniCut Studio", "speaker_0", "Speaker 1"),
                ("AI powered video editing", "speaker_0", "Speaker 1"),
                ("Built for modern creators", "speaker_1", "Speaker 2" if distinguish else "Speaker 1"),
                ("Nigeria to the world", "speaker_1", "Speaker 2" if distinguish else "Speaker 1")
            ]
            cues: List[CaptionCue] = []
            cue_dur = min(2.0, max(0.5, (duration - 0.5) / max(len(sample_phrases), 1)))
            cur = 0.2
            for item in sample_phrases:
                phrase = item[0]
                spk_id = item[1] if distinguish else None
                spk_name = item[2] if distinguish else None
                end_time = round(cur + cue_dur, 2)
                if end_time > duration:
                    break
                cues.append(
                    CaptionCue(
                        id=f"cue_{uuid.uuid4().hex[:8]}",
                        start=round(cur, 2),
                        end=end_time,
                        text=phrase,
                        style=style,
                        speaker_id=spk_id,
                        speaker_name=spk_name
                    )
                )
                cur = round(end_time + 0.2, 2)
            caption_track.cues = cues
        else:
            for c in caption_track.cues:
                c.style = style

    @classmethod
    def _apply_enhance_audio(cls, timeline: TimelineData, params: Dict[str, Any]):
        for track in timeline.tracks:
            if track.type in [TrackType.AUDIO, TrackType.VIDEO]:
                for clip in track.clips:
                    clip.volume = min(2.0, max(0.5, clip.volume * 1.15))

    @classmethod
    def _apply_remove_silence(cls, timeline: TimelineData, params: Dict[str, Any]):
        if not settings.ALLOW_PLACEHOLDER_AI:
            return  # never cut at invented timestamps
        first_asset_clip = None
        for track in timeline.tracks:
            for clip in track.clips:
                if clip.asset_id:
                    first_asset_clip = clip
                    break
            if first_asset_clip:
                break

        if first_asset_clip:
            duration = first_asset_clip.timeline_out - first_asset_clip.timeline_in
            if duration > 8.0:
                simulated_silences = [
                    {"start": round(duration * 0.2, 2), "end": round(duration * 0.2 + 0.9, 2)},
                    {"start": round(duration * 0.6, 2), "end": round(duration * 0.6 + 0.8, 2)},
                ]
                new_tl, _ = TimelineOperations.excise_silence_from_timeline(
                    timeline,
                    asset_id=first_asset_clip.asset_id,
                    silence_intervals=simulated_silences,
                    min_silence_threshold=0.5
                )
                timeline.tracks = new_tl.tracks
                timeline.duration_seconds = new_tl.duration_seconds

    @classmethod
    def _apply_add_transition(cls, timeline: TimelineData, params: Dict[str, Any]):
        """
        Attaches a validated transition to the target video track/clips.
        Architectural readiness: saves and persists transition metadata in the project.
        """
        raw_type = params.get("type", "crossfade")
        trans = Transition(
            id=params.get("id") or f"trans_{uuid.uuid4().hex[:8]}",
            type=TransitionType(raw_type) if raw_type in [t.value for t in TransitionType] else TransitionType.CROSSFADE,
            duration_seconds=float(params.get("duration_seconds", 0.5)),
            from_clip_id=params.get("from_clip_id"),
            to_clip_id=params.get("to_clip_id"),
            alignment=params.get("alignment", "center"),
            parameters=params.get("parameters", {})
        )
        for track in timeline.tracks:
            if track.type == TrackType.VIDEO:
                if track.transitions is None:
                    track.transitions = []
                track.transitions.append(trans)
                break

    @classmethod
    def _recalculate_duration(cls, timeline: TimelineData):
        max_dur = 0.0
        for track in timeline.tracks:
            if track.type in [TrackType.VIDEO, TrackType.AUDIO]:
                for clip in track.clips:
                    if clip.timeline_out > max_dur:
                        max_dur = clip.timeline_out
        if max_dur == 0.0:
            for track in timeline.tracks:
                for cue in (track.cues or []):
                    if cue.end > max_dur:
                        max_dur = cue.end
        timeline.duration_seconds = round(max_dur, 3)
