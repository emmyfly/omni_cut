import os
import tempfile
import subprocess
import pytest
from apps.worker.src.media.silence_detector import SilenceDetector
from apps.worker.src.media.timeline_ops import TimelineOperations
from apps.worker.src.media.caption_generator import CaptionGenerator
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine
from apps.worker.src.media.ffmpeg_builder import FFmpegEngine
from apps.worker.src.media.noise_reducer import NoiseReducer
from apps.worker.src.media.format_presets import FormatPresetManager, SOCIAL_MEDIA_PRESETS
from packages.timeline_spec.src.timeline_schema import TimelineData, Track, Clip, TrackType, CanvasConfig


@pytest.fixture
def video_with_silence():
    """Generates a 3.5-second video: 1s sound + 1.5s silent gap + 1s sound."""
    with tempfile.TemporaryDirectory() as temp_dir:
        video_path = os.path.join(temp_dir, "video_with_silence.mp4")
        # aevalsrc=0:d=1.5 generates exactly 1.5 seconds of silence
        cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=640x360:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-f", "lavfi", "-i", "testsrc=duration=1.5:size=640x360:rate=25",
            "-f", "lavfi", "-i", "aevalsrc=0:d=1.5",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=640x360:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
            "-filter_complex",
            "[0:v][1:a][2:v][3:a][4:v][5:a]concat=n=3:v=1:a=1[v][a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-c:a", "aac",
            video_path
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        yield video_path


def test_silence_detection(video_with_silence):
    silences = SilenceDetector.detect_silence(
        video_with_silence,
        noise_threshold_db=-30.0,
        min_silence_duration=0.8
    )
    assert len(silences) >= 1
    # Silence should be around 1.0s to 2.5s
    s = silences[0]
    assert s["duration"] >= 0.8
    assert s["start"] >= 0.8 and s["start"] <= 1.2


def test_silence_timeline_excision(video_with_silence):
    silences = SilenceDetector.detect_silence(
        video_with_silence,
        noise_threshold_db=-30.0,
        min_silence_duration=0.8
    )

    initial_timeline = TimelineData(
        version=1,
        canvas=CanvasConfig(width=640, height=360, fps=25),
        duration_seconds=3.5,
        tracks=[
            Track(
                id="trk_vid_1",
                name="Main Video",
                type=TrackType.VIDEO,
                order=0,
                clips=[
                    Clip(
                        id="clip_1",
                        asset_id="asset_silence_test",
                        timeline_in=0.0,
                        timeline_out=3.5,
                        source_in=0.0,
                        source_out=3.5,
                        speed=1.0,
                        volume=1.0
                    )
                ]
            )
        ]
    )

    new_timeline, stats = TimelineOperations.excise_silence_from_timeline(
        timeline=initial_timeline,
        asset_id="asset_silence_test",
        silence_intervals=silences,
        min_silence_threshold=0.8
    )

    assert stats["cuts_count"] >= 1
    assert stats["saved_seconds"] >= 0.8
    assert new_timeline.duration_seconds < 3.0
    # Original clip should be split into 2 sub-clips
    video_track = new_timeline.tracks[0]
    assert len(video_track.clips) == 2


def test_caption_grouping():
    sample_words = [
        {"word": "Nigeria", "start": 0.0, "end": 0.4},
        {"word": "creators", "start": 0.5, "end": 0.9},
        {"word": "are", "start": 1.0, "end": 1.2},
        {"word": "leading", "start": 1.3, "end": 1.6},
        {"word": "global", "start": 1.7, "end": 2.0},
        {"word": "culture", "start": 2.1, "end": 2.5},
        # Silence pause
        {"word": "with", "start": 3.5, "end": 3.7},
        {"word": "AI", "start": 3.8, "end": 4.1},
    ]

    cues = CaptionGenerator.group_words_into_cues(sample_words, max_words_per_cue=4, max_pause_seconds=0.5)
    assert len(cues) >= 2
    assert "Nigeria" in cues[0].text
    assert "AI" in cues[-1].text


def test_ffmpeg_render_timeline():
    with tempfile.TemporaryDirectory() as temp_dir:
        # Create two 1-second sample clips
        clip1_path = os.path.join(temp_dir, "clip1.mp4")
        clip2_path = os.path.join(temp_dir, "clip2.mp4")
        subprocess.run([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=300:duration=1",
            "-c:v", "libx264", "-c:a", "aac",
            clip1_path
        ], check=True, capture_output=True)

        subprocess.run([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=600:duration=1",
            "-c:v", "libx264", "-c:a", "aac",
            clip2_path
        ], check=True, capture_output=True)

        asset_map = {
            "asset_1": clip1_path,
            "asset_2": clip2_path
        }

        timeline = TimelineData(
            version=1,
            canvas=CanvasConfig(width=640, height=360, fps=25),
            duration_seconds=2.0,
            tracks=[
                Track(
                    id="trk_v1",
                    name="Video",
                    type=TrackType.VIDEO,
                    order=0,
                    clips=[
                        Clip(id="c1", asset_id="asset_1", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0, speed=1.0, volume=1.0),
                        Clip(id="c2", asset_id="asset_2", timeline_in=1.0, timeline_out=2.0, source_in=0.0, source_out=1.0, speed=1.0, volume=1.0),
                    ]
                )
            ]
        )

        output_path = os.path.join(temp_dir, "rendered_master.mp4")
        out_meta = FFmpegRenderEngine.render_timeline(
            timeline=timeline,
            asset_file_map=asset_map,
            output_file_path=output_path
        )

        assert os.path.exists(output_path)
        assert out_meta["duration"] >= 1.9
        assert out_meta["width"] == 640
        assert out_meta["height"] == 360
        assert out_meta["video_codec"] == "h264"


def test_noise_reducer():
    with tempfile.TemporaryDirectory() as temp_dir:
        input_media = os.path.join(temp_dir, "noisy_input.mp4")
        output_media = os.path.join(temp_dir, "denoised_output.mp4")

        # Generate 1s test media with sine wave + noise
        cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=1",
            "-c:v", "libx264", "-c:a", "aac",
            input_media
        ]
        subprocess.run(cmd, check=True, capture_output=True)

        meta = NoiseReducer.reduce_noise(
            input_file_path=input_media,
            output_file_path=output_media,
            noise_reduction_db=14.0,
            noise_floor_db=-45.0
        )

        assert os.path.exists(output_media)
        assert meta["duration"] >= 0.9
        assert meta["audio_codec"] == "aac"


def test_format_presets():
    timeline = TimelineData(
        canvas=CanvasConfig(width=1920, height=1080),
        duration_seconds=10.0,
        tracks=[]
    )

    # 1. 9:16 TikTok
    t_9_16, info_9_16 = FormatPresetManager.apply_format_preset(timeline, "9:16")
    assert t_9_16.canvas.width == 1080
    assert t_9_16.canvas.height == 1920
    assert info_9_16["dimensions"] == "1080x1920"

    # 2. 1:1 Square
    t_1_1, info_1_1 = FormatPresetManager.apply_format_preset(timeline, "1:1")
    assert t_1_1.canvas.width == 1080
    assert t_1_1.canvas.height == 1080

    # 3. 4:5 Portrait
    t_4_5, info_4_5 = FormatPresetManager.apply_format_preset(timeline, "4:5")
    assert t_4_5.canvas.width == 1080
    assert t_4_5.canvas.height == 1350

