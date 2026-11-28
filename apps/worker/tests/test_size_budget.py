"""
"Fit this size" export: the file must come out at or under the requested size, or the render must fail
loudly. It must never quietly hand back a file that is bigger than the user asked for.
"""
import os
import subprocess
import tempfile

import pytest

from packages.timeline_spec.src.timeline_schema import TimelineData, Track, Clip, TrackType, CanvasConfig
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine
from apps.worker.src.media.size_budget import plan_size_budget, minimum_size_bytes, SizeBudgetError


# ---------------------------------------------------------------- the budget maths (pure)
def test_budget_splits_into_video_and_audio_with_headroom():
    plan = plan_size_budget(target_bytes=8_000_000, duration_seconds=60, requested_audio_kbps=128)
    total_kbps = 8_000_000 * 8 / 1000 / 60                     # 1066.7 kbps if nothing else took a byte
    assert plan.audio_kbps == 128                                 # fits comfortably: keep what was asked
    assert plan.video_kbps + plan.audio_kbps < total_kbps         # headroom left for the container
    assert plan.video_kbps + plan.audio_kbps > 0.9 * total_kbps   # but not wastefully small


def test_tight_budgets_shrink_audio_instead_of_blowing_the_size():
    plan = plan_size_budget(target_bytes=1_000_000, duration_seconds=60, requested_audio_kbps=192)
    assert plan.audio_kbps < 192                 # 192 kbps audio alone would exceed a 133 kbps budget
    assert plan.audio_kbps >= 32                 # but never below a listenable floor
    assert plan.video_kbps >= 64


def test_an_impossible_size_is_refused_with_the_smallest_size_that_would_work():
    with pytest.raises(SizeBudgetError) as e:
        plan_size_budget(target_bytes=200_000, duration_seconds=600, requested_audio_kbps=128)
    smallest_mb = minimum_size_bytes(600) / 1_000_000
    assert f"{smallest_mb:.1f} MB" in str(e.value)
    assert plan_size_budget(target_bytes=minimum_size_bytes(600), duration_seconds=600, requested_audio_kbps=128)


def test_bad_inputs_are_refused():
    for kwargs in ({"target_bytes": 0, "duration_seconds": 10}, {"target_bytes": 1_000_000, "duration_seconds": 0}):
        with pytest.raises(SizeBudgetError):
            plan_size_budget(requested_audio_kbps=128, **kwargs)


# ---------------------------------------------------------------- the real render
DURATION = 6.0


@pytest.fixture(scope="module")
def hard_clip():
    """Moving pattern plus heavy noise: expensive to compress, so a size cap really has to bind."""
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "noisy.mp4")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", f"testsrc2=duration={DURATION}:size=640x360:rate=25",
             "-f", "lavfi", "-i", f"sine=frequency=440:duration={DURATION}",
             "-vf", "noise=alls=40:allf=t", "-c:v", "libx264", "-crf", "18", "-c:a", "aac", path],
            check=True, capture_output=True,
        )
        yield path


def _timeline():
    return TimelineData(
        canvas=CanvasConfig(width=640, height=360, fps=25),
        duration_seconds=DURATION,
        tracks=[Track(id="t1", name="Video", type=TrackType.VIDEO, order=0, clips=[
            Clip(id="c1", asset_id="a", timeline_in=0.0, timeline_out=DURATION, source_in=0.0, source_out=DURATION)])],
    )


def _render(clip, out, **kwargs):
    return FFmpegRenderEngine.render_timeline(
        timeline=_timeline(), asset_file_map={"a": clip}, output_file_path=out, target_preset="veryfast", **kwargs)


def test_a_sized_export_fits_and_is_still_a_full_video(hard_clip, tmp_path):
    target = 400_000
    default = tmp_path / "default.mp4"
    _render(hard_clip, str(default))
    assert default.stat().st_size > target, "test clip too easy: the cap would not bind"

    sized = tmp_path / "sized.mp4"
    info = _render(hard_clip, str(sized), target_size_bytes=target)
    size = sized.stat().st_size
    assert size <= target                         # the promise
    assert size >= 0.6 * target                   # and it used the budget rather than wasting it
    assert info["duration"] == pytest.approx(DURATION, abs=0.3)
    assert info["video_codec"] == "h264" and info["audio_codec"] == "aac"


def test_no_two_pass_leftovers_are_left_next_to_the_export(hard_clip, tmp_path):
    out = tmp_path / "sized.mp4"
    _render(hard_clip, str(out), target_size_bytes=400_000)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["sized.mp4"]


def test_a_size_that_cannot_be_met_fails_instead_of_returning_a_bigger_file(hard_clip, tmp_path):
    out = tmp_path / "tiny.mp4"
    with pytest.raises(SizeBudgetError):
        _render(hard_clip, str(out), target_size_bytes=20_000)    # far below minimum_size_bytes(6 s)
    assert not out.exists()


def test_without_a_target_size_the_export_is_unchanged(hard_clip, tmp_path, monkeypatch):
    """Default exports must still use CRF, never the two-pass path."""
    from apps.worker.src.media import ffmpeg_render_engine as eng
    seen = []
    real = eng.stream_process

    def spy(cmd, **kw):
        seen.append(cmd)
        return real(cmd, **kw)

    monkeypatch.setattr(eng, "stream_process", spy)
    _render(hard_clip, str(tmp_path / "plain.mp4"))
    assert len(seen) == 1
    assert "-crf" in seen[0] and "-pass" not in seen[0]


def _inflate_plan(monkeypatch, factor=3):
    """Make the first attempt overshoot on purpose, to exercise the size guarantee itself."""
    from apps.worker.src.media import ffmpeg_render_engine as eng
    from apps.worker.src.media.size_budget import SizePlan
    real = eng.plan_size_budget

    def inflated(*a, **kw):
        p = real(*a, **kw)
        return SizePlan(video_kbps=p.video_kbps * factor, audio_kbps=p.audio_kbps)

    monkeypatch.setattr(eng, "plan_size_budget", inflated)
    passes = []
    real_stream = eng.stream_process

    def spy(cmd, **kw):
        if "-pass" in cmd:
            passes.append(cmd[cmd.index("-pass") + 1])
        return real_stream(cmd, **kw)

    monkeypatch.setattr(eng, "stream_process", spy)
    return passes


def test_an_overshoot_is_caught_and_re_encoded_smaller(hard_clip, tmp_path, monkeypatch):
    passes = _inflate_plan(monkeypatch)
    out = tmp_path / "sized.mp4"
    _render(hard_clip, str(out), target_size_bytes=400_000)
    assert passes.count("2") >= 2, "the first attempt was meant to overshoot and be redone"
    assert out.stat().st_size <= 400_000


def test_when_retries_run_out_the_render_fails_and_leaves_no_oversized_file(hard_clip, tmp_path, monkeypatch):
    from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine as E
    _inflate_plan(monkeypatch)
    monkeypatch.setattr(E, "SIZE_RETRIES", 0)
    out = tmp_path / "sized.mp4"
    with pytest.raises(SizeBudgetError):
        _render(hard_clip, str(out), target_size_bytes=400_000)
    assert not out.exists()
