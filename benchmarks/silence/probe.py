"""
Premise check (NOT a product benchmark): how does the production fixed-threshold silence
detector behave on synthetic speech-like audio where the true gaps are known exactly?

Synthetic data limits: it only tests threshold logic against level changes, noise floors and
short intra-word dips. It says nothing about real speech, accents, breaths, music or reverb.
"""
import re
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

SR = 16000


def dbfs_rms(x):
    return 20 * np.log10(np.sqrt(np.mean(x**2)) + 1e-12)


def scale_to_rms(x, db):
    return x * 10 ** ((db - dbfs_rms(x)) / 20)


def word(rng, dur):
    """Voiced harmonics, gliding f0, syllable envelope with short dips (20-40 ms) inside the word."""
    t = np.arange(int(dur * SR)) / SR
    f0 = rng.uniform(95, 210) * (1 + 0.08 * np.sin(2 * np.pi * rng.uniform(0.5, 2) * t))
    phase = 2 * np.pi * np.cumsum(f0) / SR
    sig = sum(np.sin(k * phase) / k**0.9 for k in range(1, 28) if k * 210 < 4000)
    syl = rng.uniform(3.2, 5.0)
    env = np.abs(np.sin(np.pi * syl * t)) ** 0.6            # dips to ~0 between syllables
    env = np.maximum(env, 0.04)
    edge = np.minimum(1, np.minimum(t, dur - t) / 0.02)      # 20 ms fade in/out
    return sig * env * edge


def make_clip(seed, speech_db, noise_db, with_gaps=True, total=60.0):
    rng = np.random.default_rng(seed)
    parts, truth_speech, truth_gaps = [], [], []
    pos = 0
    while pos / SR < total:
        w = word(rng, rng.uniform(0.35, 1.1))
        w = scale_to_rms(w, speech_db + rng.uniform(-3, 3))  # per-word level wobble
        parts.append(w)
        truth_speech.append((pos / SR, (pos + len(w)) / SR))
        pos += len(w)
        gap = rng.choice([0.08, 0.15, 0.3, 0.9, 1.6, 2.5]) if with_gaps else rng.uniform(0.05, 0.2)
        g = np.zeros(int(gap * SR))
        parts.append(g)
        truth_gaps.append((pos / SR, (pos + len(g)) / SR))
        pos += len(g)
    x = np.concatenate(parts)
    # stationary broadband noise (pink-ish) at noise_db, under everything
    n = rng.standard_normal(len(x))
    spec = np.fft.rfft(n)
    spec /= np.sqrt(np.maximum(np.arange(len(spec)), 1))
    n = np.fft.irfft(spec, len(x))
    x = x + scale_to_rms(n, noise_db)
    return np.clip(x, -1, 1).astype(np.float32), truth_speech, truth_gaps


def write_wav(path, x):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((x * 32767).astype(np.int16).tobytes())


# ---------- detectors ----------
def ffmpeg_silences(path, thr_db=-32.0, d=0.6):
    r = subprocess.run(
        ["ffmpeg", "-nostats", "-i", str(path), "-af", f"silencedetect=noise={thr_db}dB:d={d}", "-f", "null", "-"],
        capture_output=True, text=True, timeout=120,
    )
    out, start = [], None
    for line in r.stderr.splitlines():
        m = re.search(r"silence_start:\s*(-?[0-9.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
        m = re.search(r"silence_end:\s*([0-9.]+)", line)
        if m and start is not None:
            out.append((start, float(m.group(1))))
            start = None
    if start is not None:  # trailing silence with no end marker
        out.append((start, len(wave.open(str(path)).readframes(10**9)) / 2 / SR))
    return out


def adaptive_silences(x, min_dur=0.6, frame=0.025, hop=0.010, floor_pct=8, speech_pct=92,
                      min_range_db=12.0, hi_frac=0.35, lo_frac=0.22):
    """Own-math prototype: noise floor and speech level are estimated from the file itself;
    two thresholds (hysteresis) sit at fractions of the floor->speech range. If the range is too
    small there is nothing to separate, so it reports no silence rather than guessing."""
    n, h = int(frame * SR), int(hop * SR)
    win = np.hanning(n)
    nfr = 1 + (len(x) - n) // h
    idx = np.arange(n)[None, :] + h * np.arange(nfr)[:, None]
    spec = np.abs(np.fft.rfft(x[idx] * win, axis=1)) ** 2
    freqs = np.fft.rfftfreq(n, 1 / SR)
    band = (freqs >= 100) & (freqs <= 4000)               # speech band: ignores rumble and hiss
    e = 10 * np.log10(spec[:, band].sum(axis=1) / n + 1e-12)
    floor, top = np.percentile(e, floor_pct), np.percentile(e, speech_pct)
    if top - floor < min_range_db:
        return [], dict(floor=floor, top=top)
    hi, lo = floor + hi_frac * (top - floor), floor + lo_frac * (top - floor)
    speech = np.zeros(nfr, bool)
    state = False
    for i, v in enumerate(e):                              # hysteresis: enter above hi, leave below lo
        state = (v > hi) if not state else (v >= lo)
        speech[i] = state
    out, start = [], None
    for i, s in enumerate(speech):
        t = i * hop
        if not s and start is None:
            start = t
        elif s and start is not None:
            if t - start >= min_dur:
                out.append((start, t))
            start = None
    if start is not None and nfr * hop - start >= min_dur:
        out.append((start, nfr * hop))
    return out, dict(floor=floor, top=top)


# ---------- scoring ----------
def mask(intervals, total):
    m = np.zeros(int(total * SR) + 1, bool)
    for a, b in intervals:
        m[int(a * SR):int(b * SR)] = True
    return m


def score(detected, truth_speech, truth_gaps, total, min_dur=0.6):
    det = mask(detected, total)
    sp = mask(truth_speech, total)
    long_gaps = [(a, b) for a, b in truth_gaps if b - a >= min_dur]
    gp = mask(long_gaps, total)
    speech_loss = (det & sp).sum() / max(sp.sum(), 1)               # fraction of speech time cut
    gap_recall = (det & gp).sum() / max(gp.sum(), 1)                # fraction of long-gap time found
    return speech_loss, gap_recall


if __name__ == "__main__":
    OUT = Path(sys.argv[1])
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    # (label, speech dBFS rms, noise dBFS rms)
    conditions = [
        ("clean studio", -20, -62),
        ("quiet room", -20, -48),
        ("normal room", -20, -40),
        ("noisy cafe", -20, -30),
        ("very noisy", -20, -24),
        ("quiet speaker/phone", -34, -52),
        ("quiet speaker, noisy", -34, -42),
    ]
    for label, sdb, ndb in conditions:
        res = {"fixed": [], "adaptive": []}
        for seed in range(4):
            x, ts, tg = make_clip(seed, sdb, ndb)
            p = OUT / f"c_{abs(sdb)}_{abs(ndb)}_{seed}.wav"
            write_wav(p, x)
            total = len(x) / SR
            res["fixed"].append(score(ffmpeg_silences(p), ts, tg, total))
            res["adaptive"].append(score(adaptive_silences(x)[0], ts, tg, total))
        for k, v in res.items():
            a = np.array(v)
            rows.append((label, sdb, ndb, k, a[:, 0].mean() * 100, a[:, 1].mean() * 100))
    # continuous speech, no real gaps: the right answer is "cut nothing"
    res = {"fixed": [], "adaptive": []}
    for seed in range(4):
        x, ts, tg = make_clip(seed, -20, -45, with_gaps=False)
        p = OUT / f"nogap_{seed}.wav"
        write_wav(p, x)
        total = len(x) / SR
        res["fixed"].append(score(ffmpeg_silences(p), ts, tg, total))
        res["adaptive"].append(score(adaptive_silences(x)[0], ts, tg, total))
    for k, v in res.items():
        a = np.array(v)
        rows.append(("continuous speech", -20, -45, k, a[:, 0].mean() * 100, np.nan))

    print(f"{'condition':<22}{'speech/noise dB':<17}{'method':<10}{'speech cut %':>13}{'long-gap found %':>18}")
    for label, sdb, ndb, k, loss, rec in rows:
        r = "n/a" if np.isnan(rec) else f"{rec:.0f}"
        print(f"{label:<22}{f'{sdb}/{ndb}':<17}{k:<10}{loss:>13.1f}{r:>18}")
