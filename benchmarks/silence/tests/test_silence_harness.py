"""
End-to-end check of the harness on short synthetic clips: dataset loading, the production baselines,
the oracle fixed threshold, the adaptive prototype, and aggregation. Real clips use the same path.

These need ffmpeg (CI installs it) but no real recordings.
"""
import json
import math
import shutil

import pytest

from benchmarks.silence import harness as H
from benchmarks.silence import labels as L

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    d = tmp_path_factory.mktemp("silence_ds")
    H.make_synthetic_dataset(d, seconds=12.0, seeds=2, classes=("clean", "noisy"))
    return d


def test_dataset_loads_with_labels_durations_and_noise_classes(dataset):
    clips = H.load_dataset(dataset)
    assert len(clips) == 4
    assert {c.noise_class for c in clips} == {"clean", "noisy"}
    for c in clips:
        # the synthetic generator stops once it passes the requested length, so it can overshoot by a word+gap
        assert 12.0 <= c.duration <= 16.0
        assert len(c.samples) == pytest.approx(c.duration * H.SAMPLE_RATE, abs=H.SAMPLE_RATE * 0.05)
        assert c.keep and all(0 <= a < b <= c.duration + 0.05 for a, b in c.keep)


def test_a_clip_without_a_label_file_is_an_error_not_a_skip(dataset, tmp_path):
    d = tmp_path / "ds"
    shutil.copytree(dataset, d)
    victim = sorted(d.glob("*.labels.txt"))[0]
    victim.unlink()
    with pytest.raises(ValueError, match=victim.name.replace(".labels.txt", "")):
        H.load_dataset(d)


def test_a_malformed_label_file_names_the_clip(dataset, tmp_path):
    d = tmp_path / "ds"
    shutil.copytree(dataset, d)
    victim = sorted(d.glob("*.labels.txt"))[0]
    victim.write_text("1.0\toops\n")
    with pytest.raises(ValueError, match=victim.name):
        H.load_dataset(d)


def test_an_empty_dataset_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="no clips"):
        H.load_dataset(tmp_path)


@pytest.fixture(scope="module")
def report(dataset):
    return H.evaluate(H.load_dataset(dataset), min_gap=0.6, clip_cost_ratio=10.0)


def test_report_covers_every_method_and_both_production_baselines(report):
    names = set(report.methods)
    assert any(n.startswith("prod_analyze") for n in names)
    assert any(n.startswith("prod_endpoint") for n in names)
    assert any(n.startswith("oracle_fixed") for n in names)
    assert "adaptive_prototype" in names


def test_the_known_failure_of_a_fixed_threshold_in_noise_is_reproduced(report):
    """Same headline as benchmarks/silence/probe.py, now through production code and the harness."""
    prod = next(n for n in report.methods if n.startswith("prod_analyze"))
    noisy_prod = report.summary(prod, "noisy")["dead_air_removed"][0]
    noisy_adaptive = report.summary("adaptive_prototype", "noisy")["dead_air_removed"][0]
    assert noisy_prod < 0.1          # noise peaks sit above -32 dB, so nothing is ever "silent"
    assert noisy_adaptive > 0.9
    clean_prod = report.summary(prod, "clean")["dead_air_removed"][0]
    assert clean_prod > 0.7          # in clean audio the fixed threshold does its job


def test_oracle_threshold_is_chosen_by_cost_and_never_costs_more_than_the_shipped_setting(report):
    oracle = next(n for n in report.methods if n.startswith("oracle_fixed"))
    prod = next(n for n in report.methods if n.startswith("prod_analyze"))
    assert report.total_cost(oracle) <= report.total_cost(prod) + 1e-9
    assert report.oracle_threshold_db in H.THRESHOLDS_DB


def test_per_clip_rows_are_complete_and_runtime_is_recorded(report):
    rows = report.rows
    assert len(rows) == 4 * len(report.methods)
    for r in rows:
        assert r["runtime_x_realtime"] > 0
        assert r["events_per_min"] >= 0
        assert 0 <= r["speech_cut_pct"] <= 100
        assert r["dead_air_removed"] is None or 0 <= r["dead_air_removed"] <= 1.0 + 1e-9


def test_adaptive_runtime_is_charged_for_decoding_like_the_ffmpeg_baselines_are(dataset):
    """FFmpeg-based methods decode inside their own call; the numpy method gets pre-decoded samples,
    so its decode time has to be added or its speed is flattered."""
    clip = H.load_dataset(dataset)[0]
    assert clip.decode_seconds > 0
    clip.decode_seconds = 5.0                       # plant a known, large decode cost
    rep = H.evaluate([clip], min_gap=0.6, thresholds=[-32])
    for r in rep.rows:
        spent = r["runtime_x_realtime"] * clip.duration
        if r["method"] == "adaptive_prototype":
            assert spent >= 5.0
        else:
            assert spent < 5.0


def test_summary_returns_mean_with_an_interval_over_clips(report):
    mean, lo, hi = report.summary("adaptive_prototype", "noisy")["speech_cut_pct"]
    assert not math.isnan(mean)
    assert lo <= mean <= hi


def test_report_serialises_to_json_and_prints_a_table(report, capsys):
    json.dumps(report.to_dict())
    H.print_report(report)
    out = capsys.readouterr().out
    assert "adaptive_prototype" in out and "noisy" in out and "oracle" in out.lower()


def test_continuous_speech_with_no_gaps_cuts_nothing_and_has_undefined_recall(tmp_path):
    H.make_synthetic_dataset(tmp_path, seconds=12.0, seeds=1, classes=("continuous",))
    rep = H.evaluate(H.load_dataset(tmp_path), min_gap=0.6, clip_cost_ratio=10.0)
    for name in rep.methods:
        row = next(r for r in rep.rows if r["method"] == name)
        assert row["dead_air_removed"] is None          # nothing to find: not a 0% or a 100%
        assert row["events_per_min"] == 0               # and nothing may be cut


def test_labels_written_by_the_synthetic_builder_parse_back(dataset):
    first = sorted(dataset.glob("*.labels.txt"))[0]
    assert L.parse_labels(first.read_text())
