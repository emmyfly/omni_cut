import os
import tempfile
import subprocess
import pytest
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, Clip, TrackType, CaptionCue, CaptionStyle, CanvasConfig
)
from apps.worker.src.media.scene_detector import SceneDetector
from apps.worker.src.media.caption_generator import CaptionGenerator
from apps.worker.src.media.caption_exporter import CaptionExporter
from apps.worker.src.media.transcription_service import TranscriptionService
from apps.worker.src.media.smart_recommender import SmartRecommender
from apps.worker.src.media.silence_detector import SilenceDetector


@pytest.fixture(autouse=True)
def _placeholder_ai_enabled():
    """These tests exercise the placeholder transcription/translation paths, which are off by default."""
    from apps.api.src.core.config import settings
    previous = settings.ALLOW_PLACEHOLDER_AI
    settings.ALLOW_PLACEHOLDER_AI = True
    yield
    settings.ALLOW_PLACEHOLDER_AI = previous


@pytest.fixture(scope="module")
def scene_test_clip():
    """Generates a synthetic clip with two distinct scenes: 2s red + 2s blue."""
    with tempfile.TemporaryDirectory() as temp_dir:
        path = os.path.join(temp_dir, "scene_cut.mp4")
        subprocess.run([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=red:s=320x240:d=2.0:r=25",
            "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=2.0:r=25",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=4.0",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-map", "2:a",
            "-c:v", "libx264", "-c:a", "aac",
            path
        ], check=True, capture_output=True)
        yield path


def test_scene_boundary_detection_and_keyframes(scene_test_clip):
    """Verifies FFmpeg scene boundary detection and keyframe image extraction."""
    scenes = SceneDetector.detect_scenes(scene_test_clip, threshold=0.3)
    assert len(scenes) >= 2, f"Expected at least 2 scenes, got {len(scenes)}"

    # First scene should be around [0, 2.0], second around [2.0, 4.0]
    assert scenes[0]["start"] == 0.0
    assert abs(scenes[0]["end"] - 2.0) <= 0.25
    assert abs(scenes[1]["start"] - 2.0) <= 0.25

    with tempfile.TemporaryDirectory() as kf_dir:
        keyframes = SceneDetector.extract_keyframes(scene_test_clip, scenes, kf_dir)
        assert len(keyframes) >= 2
        for kf in keyframes:
            assert os.path.exists(kf)
            assert os.path.getsize(kf) > 500  # Valid JPEG image


def test_representative_visual_descriptions():
    """Verifies visual content descriptions and importance tags assignment."""
    mock_scenes = [
        {"scene_index": 0, "start": 0.0, "end": 2.5, "duration": 2.5, "score": 1.0},
        {"scene_index": 1, "start": 2.5, "end": 10.0, "duration": 7.5, "score": 0.4},
        {"scene_index": 2, "start": 10.0, "end": 11.5, "duration": 1.5, "score": 0.5}
    ]
    described = SceneDetector.generate_visual_descriptions(mock_scenes)
    assert "Hook" in described[0]["description"]
    assert "intro" in described[0]["tags"]
    assert "primary shot" in described[1]["description"]
    assert "Quick b-roll" in described[2]["description"]


def test_transcription_timestamps_and_speaker_diarization():
    """Verifies word timestamps and multi-speaker separation."""
    sample_words = [
        {"word": "Welcome", "start": 0.1, "end": 0.4, "speaker_id": "spk_1", "speaker_name": "Host"},
        {"word": "today.", "start": 0.45, "end": 0.8, "speaker_id": "spk_1", "speaker_name": "Host"},
        {"word": "Yes,", "start": 1.2, "end": 1.5, "speaker_id": "spk_2", "speaker_name": "Guest"},
        {"word": "thank", "start": 1.55, "end": 1.8, "speaker_id": "spk_2", "speaker_name": "Guest"},
        {"word": "you.", "start": 1.85, "end": 2.1, "speaker_id": "spk_2", "speaker_name": "Guest"}
    ]
    with tempfile.NamedTemporaryFile(suffix=".mp4") as tmp:
        res = TranscriptionService.transcribe_audio(tmp.name, language="en-NG", mock_payload=sample_words)

        assert res["language"] == "en-NG"
        assert len(res["speakers"]) == 2
        assert "spk_1" in res["speakers"] and "spk_2" in res["speakers"]
        assert len(res["segments"]) == 2
        assert res["segments"][0]["speaker_id"] == "spk_1"
        assert res["segments"][1]["speaker_id"] == "spk_2"


def test_caption_grouping_by_speaker():
    """Verifies that captions are cleanly segmented when speaker changes."""
    words = [
        {"word": "Hello", "start": 0.0, "end": 0.3, "speaker_id": "s1", "speaker_name": "Host"},
        {"word": "world", "start": 0.35, "end": 0.6, "speaker_id": "s1", "speaker_name": "Host"},
        # Speaker switch immediately triggers a new cue card
        {"word": "Wetin", "start": 0.8, "end": 1.1, "speaker_id": "s2", "speaker_name": "Guest"},
        {"word": "dey", "start": 1.15, "end": 1.4, "speaker_id": "s2", "speaker_name": "Guest"},
        {"word": "happen?", "start": 1.45, "end": 1.8, "speaker_id": "s2", "speaker_name": "Guest"}
    ]
    cues = CaptionGenerator.group_words_into_cues(words, max_words_per_cue=5)
    assert len(cues) == 2
    assert cues[0].speaker_id == "s1"
    assert cues[0].text == "Hello world"
    assert cues[1].speaker_id == "s2"
    assert cues[1].text == "Wetin dey happen?"


def test_caption_export_srt_and_vtt():
    """Verifies formatting compliance of SRT and WebVTT outputs with speaker attribution."""
    cues = [
        CaptionCue(id="c1", start=1.5, end=3.25, text="First subtitle line", speaker_name="Narrator"),
        CaptionCue(id="c2", start=4.0, end=6.75, text="Second subtitle line", speaker_name="Guest")
    ]

    # Test SRT
    srt = CaptionExporter.to_srt(cues)
    assert "1\n00:00:01,500 --> 00:00:03,250" in srt
    assert "[Narrator]: First subtitle line" in srt
    assert "2\n00:00:04,000 --> 00:00:06,750" in srt
    assert "[Guest]: Second subtitle line" in srt

    # Test WebVTT
    vtt = CaptionExporter.to_vtt(cues)
    assert vtt.startswith("WEBVTT")
    assert "00:00:01.500 --> 00:00:03.250" in vtt
    assert "<v Narrator>First subtitle line</v>" in vtt
    assert "<v Guest>Second subtitle line</v>" in vtt


def test_smart_recommendations_generation():
    """Verifies non-destructive recommendation generation across silence, pacing, and highlights."""
    silences = [{"start": 2.0, "end": 3.5, "duration": 1.5}]
    scenes = [
        {"scene_index": 0, "start": 0.0, "end": 8.0, "duration": 8.0},
        {"scene_index": 1, "start": 8.0, "end": 25.0, "duration": 17.0},
        {"scene_index": 2, "start": 25.0, "end": 65.0, "duration": 40.0}
    ]
    transcript = {
        "words": [{"word": f"word_{i}", "start": float(i), "end": float(i) + 0.5} for i in range(20)],
        "speakers": ["speaker_0", "speaker_1"]
    }

    recs = SmartRecommender.generate_recommendations(
        duration=65.0,
        silences=silences,
        scenes=scenes,
        transcript=transcript
    )

    rec_types = {r["type"] for r in recs}
    assert "SILENCE_REMOVAL" in rec_types
    assert "SHORT_FORM_HIGHLIGHT" in rec_types
    assert "PACING_IMPROVEMENT" in rec_types
    assert "AI_CAPTIONS" in rec_types
    assert "SCENE_BOUNDARY_CUTS" in rec_types

    # Verify recommendations contain actionable non-destructive actions
    for r in recs:
        assert "action" in r
        assert "confidence" in r
        assert 0.0 <= r["confidence"] <= 1.0


def test_caption_cue_correction_on_timeline():
    """Verifies that CaptionGenerator.update_cue cleanly modifies cues."""
    cues = [
        CaptionCue(id="cue_target", start=1.0, end=3.0, text="Original typo text", speaker_name="Speaker 1")
    ]
    tl = TimelineData(
        duration_seconds=5.0,
        tracks=[
            Track(id="t_cap", name="Captions", type=TrackType.CAPTION, cues=cues)
        ]
    )

    # Perform correction
    success = CaptionGenerator.update_cue(
        timeline=tl,
        cue_id="cue_target",
        text="Corrected professional text",
        start=1.2,
        end=3.5,
        speaker_name="Host"
    )
    assert success is True

    updated_cue = tl.tracks[0].cues[0]
    assert updated_cue.text == "Corrected professional text"
    assert updated_cue.start == 1.2
    assert updated_cue.end == 3.5
    assert updated_cue.speaker_name == "Host"

