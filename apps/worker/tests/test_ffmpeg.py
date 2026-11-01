import os
import tempfile
import subprocess
import pytest
from apps.worker.src.media.ffmpeg_builder import FFmpegEngine


@pytest.fixture
def sample_video():
    """Generates a synthetic 2-second video with an audio tone for testing."""
    with tempfile.TemporaryDirectory() as temp_dir:
        video_path = os.path.join(temp_dir, "synthetic_sample.mp4")
        cmd = [
            "ffmpeg",
            "-y",
            "-f", "lavfi",
            "-i", "testsrc=duration=2:size=640x360:rate=25",
            "-f", "lavfi",
            "-i", "sine=frequency=440:duration=2",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            video_path
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        yield video_path


def test_ffmpeg_inspect(sample_video):
    metadata = FFmpegEngine.inspect(sample_video)
    assert metadata["duration"] >= 1.9
    assert metadata["width"] == 640
    assert metadata["height"] == 360
    assert metadata["fps"] == 25.0
    assert metadata["video_codec"] == "h264"
    assert metadata["audio_codec"] == "aac"


def test_ffmpeg_generate_proxy(sample_video):
    with tempfile.TemporaryDirectory() as out_dir:
        proxy_path = os.path.join(out_dir, "test_proxy.mp4")
        FFmpegEngine.generate_proxy(sample_video, proxy_path, target_height=720)
        assert os.path.exists(proxy_path)
        assert os.path.getsize(proxy_path) > 0

        # Inspect generated proxy
        proxy_meta = FFmpegEngine.inspect(proxy_path)
        assert proxy_meta["height"] == 720
        assert proxy_meta["video_codec"] == "h264"


def test_ffmpeg_extract_waveform_peaks(sample_video):
    with tempfile.TemporaryDirectory() as out_dir:
        json_path = os.path.join(out_dir, "waveform.json")
        result = FFmpegEngine.extract_waveform_peaks(sample_video, json_path, points_per_second=20)
        assert os.path.exists(json_path)
        assert "peaks" in result
        assert len(result["peaks"]) > 0
        assert result["duration"] >= 1.9
        # Sine wave tone should produce non-zero peak amplitudes
        assert any(p > 0.0 for p in result["peaks"])

