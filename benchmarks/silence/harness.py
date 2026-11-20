"""
Scoring harness for silence detection (plan: docs/benchmarks/silence_detection_plan.md).

    python -m benchmarks.silence.harness --data benchmarks/silence/data      # real labelled clips
    python -m benchmarks.silence.harness --synthetic                         # self-check on synthetic audio

Dataset layout, one trio per clip (extra files are ignored):

    <name>.wav|.mp4|...      the recording
    <name>.labels.txt        Audacity label export: the spans to KEEP (see labels.py)
    <name>.json              optional: {"noise_class": "street"}  (used to group results)

Methods scored on every clip:
  prod_analyze   production SilenceDetector as the analyze task calls it (-32 dB, 0.6 s)
  prod_endpoint  production SilenceDetector at the /edits/remove-silence defaults (-30 dB, 0.7 s)
  oracle_fixed   best SINGLE fixed threshold for this dataset, chosen by the cost model
                 (an oracle: it sees the labels, so it is the bar a new method must clear)
  adaptive_prototype   probe.adaptive_silences, the self-calibrating prototype

Results are per clip with bootstrap intervals over clips. Nothing here changes the product.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from apps.worker.src.media.silence_detector import SilenceDetector  # production code, not a copy

from . import labels as L
from . import metrics as M
from . import probe

SAMPLE_RATE = probe.SR
THRESHOLDS_DB = [-55, -50, -45, -40, -35, -32, -30, -28, -24, -20, -16]
MEDIA_EXTS = {".wav", ".mp4", ".mov", ".m4a", ".mp3", ".webm", ".mkv", ".flac", ".ogg"}
PROD_ANALYZE = (-32.0, 0.6)    # apps/worker/src/tasks/analyze.py
PROD_ENDPOINT = (-30.0, 0.7)   # SilenceRemovalRequest defaults in apps/api/src/api/v1/edits.py
METRICS = ["events_per_min", "speech_cut_pct", "dead_air_removed", "cost", "air_left_abs_median_ms",
           "runtime_x_realtime"]

# synthetic noise classes: (speech dBFS rms, noise dBFS rms, with_gaps)
SYNTHETIC_CLASSES = {
    "clean": (-20, -62, True),
    "quiet_room": (-20, -48, True),
    "room": (-20, -40, True),
    "noisy": (-20, -30, True),
    "quiet_speaker": (-34, -52, True),
    "continuous": (-20, -45, False),
}


@dataclass
class Clip:
    name: str
    path: Path
    samples: np.ndarray
    duration: float
    keep: list
    noise_class: str
    decode_seconds: float = 0.0   # time ffmpeg took to decode it; charged to methods that start from samples


# ----------------------------------------------------------------------------- loading
def decode(path: Path) -> np.ndarray:
    """Decode any media file to 16 kHz mono float32 using ffmpeg."""
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-"],
        capture_output=True, timeout=300,
    )
    if r.returncode != 0:
        raise ValueError(f"{path.name}: ffmpeg could not decode it: {r.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(r.stdout, dtype=np.float32)


def load_clip(media: Path, label_file: Path, noise_class: str = "all") -> Clip:
    t0 = time.perf_counter()
    samples = decode(media)
    decode_seconds = time.perf_counter() - t0
    duration = len(samples) / SAMPLE_RATE
    try:
        keep = L.parse_labels(label_file.read_text(), duration=duration)
    except ValueError as e:
        raise ValueError(f"{label_file.name}: {e}") from None
    return Clip(media.stem, media, samples, duration, keep, noise_class, decode_seconds)


def load_dataset(directory) -> list[Clip]:
    d = Path(directory)
    media = sorted(p for p in d.iterdir() if p.suffix.lower() in MEDIA_EXTS)
    if not media:
        raise ValueError(f"no clips found in {d}")
    missing = [p.stem for p in media if not p.with_name(p.stem + ".labels.txt").exists()]
    if missing:
        raise ValueError("no .labels.txt next to: " + ", ".join(missing))
    clips = []
    for p in media:
        meta = p.with_name(p.stem + ".json")
        noise_class = json.loads(meta.read_text()).get("noise_class", "all") if meta.exists() else "all"
        clips.append(load_clip(p, p.with_name(p.stem + ".labels.txt"), noise_class))
    return clips


def make_synthetic_dataset(directory, seconds: float = 20.0, seeds: int = 2, classes=None) -> None:
    """Write synthetic clips + keep-labels in the same layout real data uses."""
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    for cls in classes or tuple(SYNTHETIC_CLASSES):
        speech_db, noise_db, with_gaps = SYNTHETIC_CLASSES[cls]
        for seed in range(seeds):
            x, speech, _gaps = probe.make_clip(seed, speech_db, noise_db, with_gaps=with_gaps, total=seconds)
            probe.write_wav(d / f"{cls}_{seed}.wav", x)
            L.write_labels(d / f"{cls}_{seed}.labels.txt", [(a, min(b, len(x) / SAMPLE_RATE)) for a, b in speech])
            (d / f"{cls}_{seed}.json").write_text(json.dumps({"noise_class": cls, "synthetic": True}))


# ----------------------------------------------------------------------------- detectors
def _production(clip: Clip, noise_db: float, min_dur: float) -> list:
    found = SilenceDetector.detect_silence(str(clip.path), noise_threshold_db=noise_db, min_silence_duration=min_dur)
    return [(s["start"], s["end"]) for s in found]


def _adaptive(clip: Clip, min_gap: float) -> list:
    return probe.adaptive_silences(clip.samples, min_dur=min_gap)[0]


# ----------------------------------------------------------------------------- scoring
def _row(clip: Clip, method: str, cuts: list, seconds: float, min_gap: float, ratio: float) -> dict:
    boundary = M.air_left_ms(cuts, clip.keep, clip.duration, min_gap)
    return {
        "clip": clip.name,
        "noise_class": clip.noise_class,
        "method": method,
        "n_cuts": len(M.merge(cuts)),
        "events_per_min": M.word_clip_events(cuts, clip.keep) / (clip.duration / 60.0),
        "speech_cut_pct": 100.0 * M.speech_cut_fraction(cuts, clip.keep),
        "dead_air_removed": M.dead_air_removed(cuts, clip.keep, clip.duration, min_gap),
        "cost": M.cost(cuts, clip.keep, clip.duration, min_gap, ratio),
        "air_left_abs_median_ms": statistics.median(abs(v) for v in boundary) if boundary else None,
        "runtime_x_realtime": max(seconds, 1e-9) / clip.duration,
    }


def _timed(fn, *args):
    t0 = time.perf_counter()
    out = fn(*args)
    return out, time.perf_counter() - t0


@dataclass
class Report:
    methods: list
    rows: list
    oracle_threshold_db: float
    min_gap: float
    clip_cost_ratio: float

    def _select(self, method, noise_class=None):
        return [r for r in self.rows
                if r["method"] == method and (noise_class in (None, "ALL") or r["noise_class"] == noise_class)]

    def summary(self, method: str, noise_class: str | None = None) -> dict:
        rows = self._select(method, noise_class)
        return {m: M.bootstrap_ci([r[m] for r in rows]) for m in METRICS}

    def total_cost(self, method: str) -> float:
        return sum(r["cost"] for r in self._select(method))

    def noise_classes(self) -> list:
        return sorted({r["noise_class"] for r in self.rows})

    def to_dict(self) -> dict:
        return {"methods": self.methods, "oracle_threshold_db": self.oracle_threshold_db, "min_gap": self.min_gap,
                "clip_cost_ratio": self.clip_cost_ratio, "rows": self.rows}


def evaluate(clips: list, min_gap: float = 0.6, clip_cost_ratio: float = 10.0,
             thresholds=THRESHOLDS_DB) -> Report:
    per_clip: dict = {}
    for clip in clips:
        sweep = {t: _timed(_production, clip, float(t), min_gap) for t in thresholds}
        per_clip[clip.name] = {
            "analyze": _timed(_production, clip, *PROD_ANALYZE),
            "endpoint": _timed(_production, clip, *PROD_ENDPOINT),
            "sweep": sweep,
            "adaptive": _timed(_adaptive, clip, min_gap),
        }

    def sweep_cost(t):
        return sum(M.cost(per_clip[c.name]["sweep"][t][0], c.keep, c.duration, min_gap, clip_cost_ratio)
                   for c in clips)

    best = min(thresholds, key=sweep_cost)           # the oracle sees the labels: an upper bar, not a product
    names = {
        "analyze": f"prod_analyze({PROD_ANALYZE[0]:g}dB,{PROD_ANALYZE[1]:g}s)",
        "endpoint": f"prod_endpoint({PROD_ENDPOINT[0]:g}dB,{PROD_ENDPOINT[1]:g}s)",
        "oracle": f"oracle_fixed({best:g}dB)",
        "adaptive": "adaptive_prototype",
    }
    rows = []
    for clip in clips:
        pc = per_clip[clip.name]
        for key, (cuts, secs) in (("analyze", pc["analyze"]), ("endpoint", pc["endpoint"]),
                                  ("oracle", pc["sweep"][best]), ("adaptive", pc["adaptive"])):
            if key == "adaptive":
                secs += clip.decode_seconds   # the ffmpeg methods decode inside their call; so must this one
            rows.append(_row(clip, names[key], cuts, secs, min_gap, clip_cost_ratio))
    return Report(list(names.values()), rows, float(best), min_gap, clip_cost_ratio)


# ----------------------------------------------------------------------------- output
def _fmt(ci, scale: float = 1.0, digits: int = 2) -> str:
    mean, lo, hi = ci
    if math.isnan(mean):
        return "n/a"
    if math.isnan(lo):
        return f"{mean * scale:.{digits}f} [n<2]"
    return f"{mean * scale:.{digits}f} [{lo * scale:.{digits}f}-{hi * scale:.{digits}f}]"


def print_report(rep: Report, synthetic: bool = False) -> None:
    if synthetic:
        print("SYNTHETIC data: this checks the harness and the threshold logic only; "
              "it says nothing about real recordings.\n")
    print(f"min gap {rep.min_gap:g}s | clip cost ratio {rep.clip_cost_ratio:g} | oracle threshold "
          f"{rep.oracle_threshold_db:g} dB (chosen on these same clips, so it flatters the fixed baseline)")
    print("mean over clips [95% bootstrap interval over clips]; word clips/min and speech cut: lower is better;"
          " dead air removed: higher is better")
    print("x realtime includes decoding for every method. Intervals from fewer than ~5 clips are not meaningful.\n")
    head = f"{'method':<28}{'word clips/min':>22}{'speech cut %':>22}{'dead air removed %':>24}{'x realtime':>24}"
    for cls in ["ALL"] + rep.noise_classes():
        n = len({r['clip'] for r in rep._select(rep.methods[0], cls)})
        print(f"== {cls}  ({n} clips)")
        print(head)
        for m in rep.methods:
            s = rep.summary(m, cls)
            print(f"{m:<28}{_fmt(s['events_per_min']):>22}{_fmt(s['speech_cut_pct']):>22}"
                  f"{_fmt(s['dead_air_removed'], 100, 0):>24}{_fmt(s['runtime_x_realtime'], 1, 3):>24}")
        print()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--data", help="directory of clips + .labels.txt files")
    src.add_argument("--synthetic", action="store_true", help="generate and score synthetic clips (harness self-check)")
    ap.add_argument("--min-gap", type=float, default=0.6)
    ap.add_argument("--clip-cost-ratio", type=float, default=10.0)
    ap.add_argument("--json", help="write the full per-clip results here")
    args = ap.parse_args(argv)

    if args.synthetic:
        with tempfile.TemporaryDirectory() as tmp:
            make_synthetic_dataset(tmp)
            rep = evaluate(load_dataset(tmp), args.min_gap, args.clip_cost_ratio)
    else:
        rep = evaluate(load_dataset(args.data), args.min_gap, args.clip_cost_ratio)
    print_report(rep, synthetic=args.synthetic)
    if args.json:
        Path(args.json).write_text(json.dumps(rep.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
