import os
import tempfile
import subprocess
import pytest
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, Clip, TrackType, CanvasConfig,
    Transition, TransitionType
)
from apps.worker.src.media.ffmpeg_render_engine import (
    FFmpegRenderEngine, RenderingValidationException, RenderingCancelledException
)
from apps.worker.src.media.ffmpeg_builder import FFmpegEngine


@pytest.fixture(scope="module")
def synthetic_media_files():
    """Generates two fast 1.0-second synthetic test clips using lavfi."""
    with tempfile.TemporaryDirectory() as temp_dir:
        path_a = os.path.join(temp_dir, "clip_a.mp4")
        path_b = os.path.join(temp_dir, "clip_b.mp4")

        # Clip A: 320x240, 25fps, 1s duration, 440Hz tone
        subprocess.run([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=1.0:size=320x240:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0",
            "-c:v", "libx264", "-c:a", "aac",
            path_a
        ], check=True, capture_output=True)

        # Clip B: 320x240, 25fps, 1.0s duration, 880Hz tone
        subprocess.run([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=1.0:size=320x240:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=880:duration=1.0",
            "-c:v", "libx264", "-c:a", "aac",
            path_b
        ], check=True, capture_output=True)

        yield {"asset_a": path_a, "asset_b": path_b}


def test_single_clip_rendering(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_path = os.path.join(out_dir, "single_output.mp4")
        timeline = TimelineData(
            canvas=CanvasConfig(width=640, height=360, fps=25),
            duration_seconds=1.0,
            tracks=[
                Track(
                    id="t1",
                    name="Video",
                    type=TrackType.VIDEO,
                    order=0,
                    clips=[
                        Clip(id="c1", asset_id="asset_a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0)
                    ]
                )
            ]
        )

        out_info = FFmpegRenderEngine.render_timeline(
            timeline=timeline,
            asset_file_map=synthetic_media_files,
            output_file_path=out_path
        )

        assert os.path.exists(out_path)
        assert out_info["width"] == 640
        assert out_info["height"] == 360
        assert abs(out_info["duration"] - 1.0) <= 0.15
        assert out_info["video_codec"] == "h264"
        assert out_info["audio_codec"] == "aac"


def test_multi_clip_cut_rendering(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_path = os.path.join(out_dir, "multi_cut_output.mp4")
        timeline = TimelineData(
            canvas=CanvasConfig(width=640, height=360, fps=25),
            duration_seconds=2.0,
            tracks=[
                Track(
                    id="t1",
                    name="Video",
                    type=TrackType.VIDEO,
                    order=0,
                    clips=[
                        Clip(id="c1", asset_id="asset_a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0),
                        Clip(id="c2", asset_id="asset_b", timeline_in=1.0, timeline_out=2.0, source_in=0.0, source_out=1.0)
                    ]
                )
            ]
        )

        out_info = FFmpegRenderEngine.render_timeline(
            timeline=timeline,
            asset_file_map=synthetic_media_files,
            output_file_path=out_path
        )

        assert abs(out_info["duration"] - 2.0) <= 0.15
        assert out_info["width"] == 640
        assert out_info["height"] == 360


def test_trimming_accuracy(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_path = os.path.join(out_dir, "trimmed_output.mp4")
        # Trim from 0.2s to 0.7s (exact 0.5s duration)
        timeline = TimelineData(
            canvas=CanvasConfig(width=640, height=360, fps=25),
            duration_seconds=0.5,
            tracks=[
                Track(
                    id="t1",
                    name="Video",
                    type=TrackType.VIDEO,
                    order=0,
                    clips=[
                        Clip(id="c1", asset_id="asset_a", timeline_in=0.0, timeline_out=0.5, source_in=0.2, source_out=0.7)
                    ]
                )
            ]
        )

        out_info = FFmpegRenderEngine.render_timeline(
            timeline=timeline,
            asset_file_map=synthetic_media_files,
            output_file_path=out_path
        )

        # Verify accurate trimming with FFprobe
        assert abs(out_info["duration"] - 0.5) <= 0.10


def test_aspect_ratio_conversion(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_9_16 = os.path.join(out_dir, "vertical_9_16.mp4")
        out_1_1 = os.path.join(out_dir, "square_1_1.mp4")

        timeline = TimelineData(
            canvas=CanvasConfig(width=640, height=360, fps=25),
            duration_seconds=1.0,
            tracks=[
                Track(
                    id="t1",
                    name="Video",
                    type=TrackType.VIDEO,
                    order=0,
                    clips=[
                        Clip(id="c1", asset_id="asset_a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0)
                    ]
                )
            ]
        )

        # 9:16 Vertical Render
        info_vertical = FFmpegRenderEngine.render_timeline(
            timeline=timeline,
            asset_file_map=synthetic_media_files,
            output_file_path=out_9_16,
            target_width=1080,
            target_height=1920
        )
        assert info_vertical["width"] == 1080
        assert info_vertical["height"] == 1920

        # 1:1 Square Render
        info_square = FFmpegRenderEngine.render_timeline(
            timeline=timeline,
            asset_file_map=synthetic_media_files,
            output_file_path=out_1_1,
            target_width=1080,
            target_height=1080
        )
        assert info_square["width"] == 1080
        assert info_square["height"] == 1080


def test_audio_retention_and_track_muting(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        # 1. Audio retained with volume adjustment
        out_audio = os.path.join(out_dir, "audio_active.mp4")
        tl_audio = TimelineData(
            duration_seconds=1.0,
            tracks=[
                Track(
                    id="t1",
                    name="Video",
                    type=TrackType.VIDEO,
                    order=0,
                    clips=[
                        Clip(id="c1", asset_id="asset_a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0, volume=1.5)
                    ]
                )
            ]
        )
        info1 = FFmpegRenderEngine.render_timeline(tl_audio, synthetic_media_files, out_audio)
        assert info1["audio_codec"] == "aac"

        # 2. Track muted
        out_muted = os.path.join(out_dir, "audio_muted.mp4")
        tl_muted = TimelineData(
            duration_seconds=1.0,
            tracks=[
                Track(
                    id="t1",
                    name="Video",
                    type=TrackType.VIDEO,
                    order=0,
                    muted=True,
                    clips=[
                        Clip(id="c1", asset_id="asset_a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0)
                    ]
                )
            ]
        )
        info2 = FFmpegRenderEngine.render_timeline(tl_muted, synthetic_media_files, out_muted)
        assert info2["audio_codec"] == "aac"


def test_crossfade_and_fade_transitions(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_xfade = os.path.join(out_dir, "crossfade.mp4")

        # Two 1-second clips with a 0.25s crossfade transition
        track = Track(
            id="t1",
            name="Video",
            type=TrackType.VIDEO,
            order=0,
            clips=[
                Clip(id="c1", asset_id="asset_a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0),
                Clip(id="c2", asset_id="asset_b", timeline_in=1.0, timeline_out=2.0, source_in=0.0, source_out=1.0)
            ],
            transitions=[
                Transition(id="trans_1", type=TransitionType.CROSSFADE, duration_seconds=0.25, from_clip_id="c1", to_clip_id="c2")
            ]
        )
        tl_xfade = TimelineData(duration_seconds=1.75, tracks=[track])

        info = FFmpegRenderEngine.render_timeline(tl_xfade, synthetic_media_files, out_xfade)
        assert os.path.exists(out_xfade)
        # Expected duration is around 1.0 + 1.0 - 0.25 = 1.75s
        assert abs(info["duration"] - 1.75) <= 0.20


def test_dip_to_black_transition(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_dip = os.path.join(out_dir, "dip_to_black.mp4")

        track = Track(
            id="t1",
            name="Video",
            type=TrackType.VIDEO,
            order=0,
            clips=[
                Clip(id="c1", asset_id="asset_a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0),
                Clip(id="c2", asset_id="asset_b", timeline_in=1.0, timeline_out=2.0, source_in=0.0, source_out=1.0)
            ],
            transitions=[
                Transition(id="trans_dip", type=TransitionType.DIP_TO_BLACK, duration_seconds=0.25)
            ]
        )
        tl_dip = TimelineData(duration_seconds=1.75, tracks=[track])

        info = FFmpegRenderEngine.render_timeline(tl_dip, synthetic_media_files, out_dip)
        assert os.path.exists(out_dip)
        assert abs(info["duration"] - 1.75) <= 0.20


def test_fade_in_and_fade_out_clip_transitions(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_fade = os.path.join(out_dir, "fade_in_out.mp4")

        track = Track(
            id="t1",
            name="Video",
            type=TrackType.VIDEO,
            order=0,
            clips=[
                Clip(
                    id="c1",
                    asset_id="asset_a",
                    timeline_in=0.0,
                    timeline_out=1.0,
                    source_in=0.0,
                    source_out=1.0,
                    transition_in=Transition(id="t_in", type=TransitionType.FADE_IN, duration_seconds=0.3),
                    transition_out=Transition(id="t_out", type=TransitionType.FADE_OUT, duration_seconds=0.3)
                )
            ]
        )
        tl = TimelineData(duration_seconds=1.0, tracks=[track])

        info = FFmpegRenderEngine.render_timeline(tl, synthetic_media_files, out_fade)
        assert os.path.exists(out_fade)
        assert abs(info["duration"] - 1.0) <= 0.15


def test_multi_track_video_overlay(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_comp = os.path.join(out_dir, "overlay_composite.mp4")

        track_base = Track(
            id="t_base",
            name="Main Video",
            type=TrackType.VIDEO,
            order=0,
            clips=[
                Clip(id="c1", asset_id="asset_a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0)
            ]
        )
        track_overlay = Track(
            id="t_overlay",
            name="B-Roll Overlay",
            type=TrackType.VIDEO,
            order=1,
            clips=[
                Clip(id="c2", asset_id="asset_b", timeline_in=0.2, timeline_out=0.8, source_in=0.0, source_out=0.6)
            ]
        )
        tl = TimelineData(duration_seconds=1.0, tracks=[track_base, track_overlay])

        info = FFmpegRenderEngine.render_timeline(tl, synthetic_media_files, out_comp)
        assert os.path.exists(out_comp)
        assert abs(info["duration"] - 1.0) <= 0.15


def test_multi_track_audio_mixing(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_mix = os.path.join(out_dir, "audio_mix.mp4")

        video_track = Track(
            id="t_v",
            name="Dialogue Video",
            type=TrackType.VIDEO,
            order=0,
            clips=[
                Clip(id="cv", asset_id="asset_a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0, volume=1.0)
            ]
        )
        audio_track = Track(
            id="t_a",
            name="Music Track",
            type=TrackType.AUDIO,
            order=1,
            clips=[
                Clip(id="ca", asset_id="asset_b", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0, volume=0.5)
            ]
        )
        tl = TimelineData(duration_seconds=1.0, tracks=[video_track, audio_track])

        info = FFmpegRenderEngine.render_timeline(tl, synthetic_media_files, out_mix)
        assert os.path.exists(out_mix)
        assert info["audio_codec"] == "aac"


def test_invalid_project_data_rejected(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_path = os.path.join(out_dir, "invalid.mp4")

        # Empty timeline with no clips
        tl_empty = TimelineData(duration_seconds=0.0, tracks=[])
        with pytest.raises(RenderingValidationException):
            FFmpegRenderEngine.render_timeline(tl_empty, synthetic_media_files, out_path)

        # Missing asset mapping
        tl_missing = TimelineData(
            duration_seconds=1.0,
            tracks=[
                Track(
                    id="t1",
                    name="Video",
                    type=TrackType.VIDEO,
                    clips=[Clip(id="c1", asset_id="non_existent", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0)]
                )
            ]
        )
        with pytest.raises(RenderingValidationException):
            FFmpegRenderEngine.render_timeline(tl_missing, synthetic_media_files, out_path)


def test_rendering_cancellation(synthetic_media_files):
    with tempfile.TemporaryDirectory() as out_dir:
        out_path = os.path.join(out_dir, "cancelled.mp4")
        timeline = TimelineData(
            duration_seconds=1.0,
            tracks=[
                Track(
                    id="t1",
                    name="Video",
                    type=TrackType.VIDEO,
                    clips=[Clip(id="c1", asset_id="asset_a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0)]
                )
            ]
        )

        with pytest.raises(RenderingCancelledException):
            FFmpegRenderEngine.render_timeline(
                timeline=timeline,
                asset_file_map=synthetic_media_files,
                output_file_path=out_path,
                is_cancelled=lambda: True
            )

        assert not os.path.exists(out_path)

