"""
A render whose FFmpeg stalls (prints nothing) must still time out and still be cancellable.
The old loop blocked reading stderr, so neither the timeout nor cancellation could ever take effect.
"""
import os
import sys
import tempfile
import time
import subprocess
from unittest.mock import patch

import pytest

from packages.timeline_spec.src.timeline_schema import TimelineData, Track, Clip, TrackType, CanvasConfig
from apps.worker.src.media import ffmpeg_render_engine as engine_module
from apps.worker.src.media.errors import FFmpegError, FFmpegTimeout
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine, RenderingCancelledException
from apps.worker.src.media.process_runner import stream_process as real_stream_process

HANG = [sys.executable, "-c", "import time; time.sleep(60)"]


@pytest.fixture(scope="module")
def clip():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "a.mp4")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=1.0:size=320x240:rate=25",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0", "-c:v", "libx264", "-c:a", "aac", path],
            check=True, capture_output=True,
        )
        yield path


def _timeline():
    return TimelineData(
        canvas=CanvasConfig(width=640, height=360, fps=25),
        duration_seconds=1.0,
        tracks=[Track(id="t1", name="Video", type=TrackType.VIDEO, order=0, clips=[
            Clip(id="c1", asset_id="a", timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0)])],
    )


def _render(clip, out_dir, **kwargs):
    return FFmpegRenderEngine.render_timeline(
        timeline=_timeline(), asset_file_map={"a": clip},
        output_file_path=os.path.join(out_dir, "out.mp4"), **kwargs,
    )


def _hanging_stream(timeout_override=None):
    """The real runner, but executing a process that hangs silently instead of FFmpeg."""
    def fake(cmd, **kw):
        if timeout_override is not None:
            kw["timeout"] = timeout_override
        return real_stream_process(HANG, **kw)
    return fake


def test_a_stalled_render_times_out_instead_of_hanging(clip):
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as out, \
         patch.object(engine_module, "stream_process", _hanging_stream(timeout_override=1.0)):
        with pytest.raises(FFmpegTimeout) as exc:
            _render(clip, out)
    assert "timed out" in str(exc.value)
    assert time.monotonic() - started < 10


def test_a_stalled_render_can_be_cancelled(clip):
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as out, \
         patch.object(engine_module, "stream_process", _hanging_stream()):
        with pytest.raises(RenderingCancelledException):
            _render(clip, out, is_cancelled=lambda: time.monotonic() - t0 > 0.5)
    assert time.monotonic() - t0 < 10


def test_render_limit_is_scaled_to_duration_with_a_floor(clip):
    seen = {}

    def spy(cmd, **kw):
        seen.update(kw)
        return 1, ["ffmpeg: simulated failure\n"]

    with tempfile.TemporaryDirectory() as out, patch.object(engine_module, "stream_process", spy):
        with pytest.raises(FFmpegError) as exc:
            _render(clip, out)
    assert seen["timeout"] == 180.0  # max(180, 10 x 1s)
    assert "simulated failure" in str(exc.value)
