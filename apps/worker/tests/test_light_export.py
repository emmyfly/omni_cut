"""
Light exports (no export worker, so the render runs on the small shared server): at most 720p and
FFmpeg settings that keep memory low. The normal path must be unchanged.
"""
import os
import subprocess
import tempfile

import pytest

from packages.timeline_spec.src.timeline_schema import TimelineData, Track, Clip, TrackType, CanvasConfig
from apps.worker.src.media import light_export as le
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine


@pytest.mark.parametrize("size, expected", [
    ((1920, 1080), (1280, 720)),
    ((1080, 1920), (720, 1280)),
    ((1080, 1080), (720, 720)),
    ((1080, 1350), (720, 900)),
    ((1280, 720), (1280, 720)),      # already small enough: untouched
    ((640, 360), (640, 360)),
])
def test_dimensions_are_capped_at_720p_keeping_the_shape(size, expected):
    assert le.clamp_dimensions(*size) == expected


def test_capped_dimensions_are_always_even():
    for w, h in [(1921, 1081), (1000, 1777), (2560, 1097)]:
        cw, ch = le.clamp_dimensions(w, h)
        assert cw % 2 == 0 and ch % 2 == 0 and min(cw, ch) <= le.MAX_SHORT_SIDE + 1


@pytest.mark.parametrize("asked, used", [("fast", "veryfast"), ("medium", "veryfast"), ("slow", "veryfast"),
                                         ("veryfast", "veryfast"), ("ultrafast", "ultrafast"), ("nonsense", "veryfast")])
def test_slow_presets_are_capped_but_faster_ones_kept(asked, used):
    assert le.light_preset(asked) == used


# ---------------------------------------------------------------- the FFmpeg command
DUR = 2.0


@pytest.fixture(scope="module")
def clip():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "c.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=duration={DUR}:size=640x360:rate=25",
                        "-f", "lavfi", "-i", f"sine=duration={DUR}", "-c:v", "libx264", "-c:a", "aac", path],
                       check=True, capture_output=True)
        yield path


def _render(clip, out, monkeypatch, **kw):
    from apps.worker.src.media import ffmpeg_render_engine as eng
    seen = []
    real = eng.stream_process
    monkeypatch.setattr(eng, "stream_process", lambda cmd, **k: (seen.append(cmd), real(cmd, **k))[1])
    tl = TimelineData(canvas=CanvasConfig(width=640, height=360, fps=25), duration_seconds=DUR,
                      tracks=[Track(id="t", name="V", type=TrackType.VIDEO, order=0, clips=[
                          Clip(id="c", asset_id="a", timeline_in=0, timeline_out=DUR, source_in=0, source_out=DUR)])])
    info = FFmpegRenderEngine.render_timeline(timeline=tl, asset_file_map={"a": clip}, output_file_path=out,
                                              target_preset="fast", **kw)
    return info, seen


def _after(cmd, flag):
    return [cmd[i + 1] for i, a in enumerate(cmd) if a == flag]


def test_a_light_export_uses_the_low_memory_settings_and_still_works(clip, tmp_path, monkeypatch):
    info, seen = _render(clip, str(tmp_path / "o.mp4"), monkeypatch, low_resource=True)
    cmd = seen[0]
    i = cmd.index("-i")
    assert cmd[i - 2:i] == ["-threads", "1"]                       # single-threaded decoding
    assert _after(cmd, "-filter_complex_threads") == ["1"]
    assert _after(cmd, "-threads")[-1] == str(le.ENCODER_THREADS)   # encoder threads (the last -threads)
    assert _after(cmd, "-x264-params") == [f"rc-lookahead={le.LOOKAHEAD_FRAMES}"]
    assert _after(cmd, "-preset") == ["veryfast"]
    assert info["duration"] == pytest.approx(DUR, abs=0.3)
    assert info["video_codec"] == "h264" and info["audio_codec"] == "aac"


def test_a_light_sized_export_uses_the_light_settings_in_both_passes(clip, tmp_path, monkeypatch):
    _, seen = _render(clip, str(tmp_path / "o.mp4"), monkeypatch, low_resource=True, target_size_bytes=400_000)
    passes = [c for c in seen if "-pass" in c]
    assert len(passes) >= 2
    assert all(_after(c, "-x264-params") and _after(c, "-preset") == ["veryfast"] for c in passes)


def test_a_normal_export_is_unchanged(clip, tmp_path, monkeypatch):
    _, seen = _render(clip, str(tmp_path / "o.mp4"), monkeypatch)
    cmd = seen[0]
    assert "-x264-params" not in cmd and "-filter_complex_threads" not in cmd
    assert cmd[cmd.index("-i") - 1] == "-y"                         # nothing inserted before the input
    assert _after(cmd, "-preset") == ["fast"]
