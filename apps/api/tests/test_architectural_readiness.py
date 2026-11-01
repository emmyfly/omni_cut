import pytest
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, Clip, CaptionCue, CaptionStyle, TrackType,
    AspectRatio, CanvasConfig, EditAction, EditActionType,
    Transition, TransitionType
)
from apps.api.src.ai.compiler import EditPlanCompiler


def test_phase7_legacy_timeline_backward_compatibility():
    """
    Ensure existing Phase 7 serialized projects deserialize seamlessly
    without errors when loaded into the updated schema.
    """
    legacy_timeline_json = {
        "version": 1,
        "canvas": {
            "width": 1920,
            "height": 1080,
            "fps": 30.0,
            "aspect_ratio": "16:9"
        },
        "duration_seconds": 12.5,
        "tracks": [
            {
                "id": "track_video_1",
                "name": "Main Video",
                "type": "video",
                "muted": False,
                "locked": False,
                "order": 0,
                "clips": [
                    {
                        "id": "clip_legacy_1",
                        "asset_id": "asset_100",
                        "timeline_in": 0.0,
                        "timeline_out": 12.5,
                        "source_in": 1.0,
                        "source_out": 13.5,
                        "speed": 1.0,
                        "volume": 1.0
                    }
                ],
                "cues": []
            },
            {
                "id": "track_caption_1",
                "name": "Subtitles",
                "type": "caption",
                "muted": False,
                "locked": False,
                "order": 1,
                "clips": [],
                "cues": [
                    {
                        "id": "cue_legacy_1",
                        "start": 1.0,
                        "end": 4.5,
                        "text": "Welcome back to our channel."
                    }
                ]
            }
        ]
    }

    # Deserialization test
    parsed = TimelineData.model_validate(legacy_timeline_json)
    assert parsed.duration_seconds == 12.5
    assert len(parsed.tracks) == 2

    # Check that legacy clip has None transitions and remains valid
    v_clip = parsed.tracks[0].clips[0]
    assert v_clip.transition_in is None
    assert v_clip.transition_out is None

    # Check that legacy track has empty transitions and None speaker_id
    assert parsed.tracks[0].transitions == []
    assert parsed.tracks[0].speaker_id is None

    # Check that legacy cue has None speaker_id and confidence
    c_cue = parsed.tracks[1].cues[0]
    assert c_cue.speaker_id is None
    assert c_cue.confidence is None
    assert c_cue.words is None


def test_multi_speaker_transcription_readiness():
    """
    Verify schema supports multi-speaker metadata: speaker IDs, speaker labels,
    confidence metrics, word timestamps, and speaker-dedicated tracks.
    """
    cue_host = CaptionCue(
        id="cue_h1",
        start=0.5,
        end=3.2,
        text="Welcome to the interview.",
        speaker_id="speaker_0",
        speaker_name="Host",
        confidence=0.98,
        words=[
            {"word": "Welcome", "start": 0.5, "end": 0.9, "confidence": 0.99, "speaker_id": "speaker_0"},
            {"word": "to", "start": 0.9, "end": 1.1, "confidence": 0.98, "speaker_id": "speaker_0"},
            {"word": "the", "start": 1.1, "end": 1.3, "confidence": 0.97, "speaker_id": "speaker_0"},
            {"word": "interview.", "start": 1.3, "end": 3.2, "confidence": 0.98, "speaker_id": "speaker_0"}
        ]
    )

    cue_guest = CaptionCue(
        id="cue_g1",
        start=3.5,
        end=6.0,
        text="Glad to be here with you.",
        speaker_id="speaker_1",
        speaker_name="Guest",
        confidence=0.94,
        style=CaptionStyle(color="#00FFAA", speaker_color="#00FFAA")
    )

    track_host = Track(
        id="track_cap_host",
        name="Host Captions",
        type=TrackType.CAPTION,
        order=1,
        speaker_id="speaker_0",
        cues=[cue_host]
    )

    track_guest = Track(
        id="track_cap_guest",
        name="Guest Captions",
        type=TrackType.CAPTION,
        order=2,
        speaker_id="speaker_1",
        cues=[cue_guest]
    )

    timeline = TimelineData(
        duration_seconds=6.0,
        tracks=[track_host, track_guest]
    )

    # Test serialization and roundtrip
    dumped = timeline.model_dump()
    reloaded = TimelineData.model_validate(dumped)

    assert reloaded.tracks[0].speaker_id == "speaker_0"
    assert reloaded.tracks[1].speaker_id == "speaker_1"
    assert reloaded.tracks[0].cues[0].confidence == 0.98
    assert reloaded.tracks[1].cues[0].speaker_name == "Guest"
    assert len(reloaded.tracks[0].cues[0].words) == 4


def test_multi_track_and_transition_readiness():
    """
    Verify schema can represent multi-track layers, clip overlaps, and transition
    specifications without claiming immediate visual rendering.
    """
    track1 = Track(
        id="t1",
        name="A-Roll (Primary)",
        type=TrackType.VIDEO,
        order=0,
        clips=[
            Clip(id="c1", asset_id="a1", timeline_in=0.0, timeline_out=10.0, source_in=0.0, source_out=10.0)
        ]
    )
    # Track 2 overlaps with Track 1 between 6.0s and 10.0s (4s overlap)
    track2 = Track(
        id="t2",
        name="B-Roll (Overlay)",
        type=TrackType.VIDEO,
        order=1,
        clips=[
            Clip(id="c2", asset_id="a2", timeline_in=6.0, timeline_out=14.0, source_in=0.0, source_out=8.0)
        ]
    )

    transition = Transition(
        id="trans_1",
        type=TransitionType.CROSSFADE,
        duration_seconds=1.0,
        from_clip_id="c1",
        to_clip_id="c2",
        alignment="center"
    )
    track1.transitions.append(transition)

    timeline = TimelineData(duration_seconds=14.0, tracks=[track1, track2])
    assert len(timeline.tracks) == 2
    assert timeline.tracks[0].transitions[0].type == TransitionType.CROSSFADE
    assert timeline.tracks[0].transitions[0].duration_seconds == 1.0


def test_compiler_transition_validation_and_disclaimer():
    """
    Test that ADD_TRANSITION action is properly validated, attached to schema,
    and explicitly emits an architectural readiness note explaining that rendering is deferred.
    """
    canvas = CanvasConfig(width=1920, height=1080, aspect_ratio=AspectRatio.HORIZONTAL_16_9)
    v_track = Track(
        id="t_v",
        name="Video",
        type=TrackType.VIDEO,
        order=0,
        clips=[
            Clip(id="c1", asset_id="a1", timeline_in=0.0, timeline_out=8.0, source_in=0.0, source_out=8.0),
            Clip(id="c2", asset_id="a2", timeline_in=8.0, timeline_out=16.0, source_in=0.0, source_out=8.0)
        ]
    )
    timeline = TimelineData(canvas=canvas, duration_seconds=16.0, tracks=[v_track])

    raw_plan = {
        "id": "plan_trans",
        "project_id": "proj_trans",
        "user_prompt": "Add a crossfade transition between clips",
        "summary": "Add 1s crossfade",
        "actions": [
            {
                "action_type": "ADD_TRANSITION",
                "description": "Crossfade transition between c1 and c2",
                "parameters": {
                    "type": "crossfade",
                    "duration_seconds": 1.0,
                    "from_clip_id": "c1",
                    "to_clip_id": "c2"
                }
            }
        ]
    }

    # 1. Validate plan
    plan = EditPlanCompiler.validate_plan(raw_plan, timeline)
    assert len(plan.actions) == 1
    assert plan.actions[0].action_type == EditActionType.ADD_TRANSITION

    # Check the explicit disclaimer/note in validation_warnings
    warning_text = " ".join(plan.validation_warnings).lower()
    assert "architectural readiness" in warning_text
    assert "deferred" in warning_text
    assert "transition rendering" in warning_text

    # 2. Apply plan
    new_timeline = EditPlanCompiler.apply_plan(plan, timeline)
    # Must preserve transition in track.transitions
    assert len(new_timeline.tracks[0].transitions) == 1
    t = new_timeline.tracks[0].transitions[0]
    assert t.type == TransitionType.CROSSFADE
    assert t.duration_seconds == 1.0
    assert t.from_clip_id == "c1"
    assert t.to_clip_id == "c2"

