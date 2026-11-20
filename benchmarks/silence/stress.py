"""Where does the global-percentile adaptive prototype break? (synthetic, same caveats as probe.py)"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import probe as P  # noqa: E402  (main-guarded, safe to import)

SR = P.SR
OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)


def pink(rng, n):
    s = np.fft.rfft(rng.standard_normal(n))
    s /= np.sqrt(np.maximum(np.arange(len(s)), 1))
    return np.fft.irfft(s, n)


def build(seed, speech_db, noise_db_fn, gaps_choices, gap_probs, total=60.0):
    rng = np.random.default_rng(seed)
    parts, sp, gp, pos = [], [], [], 0
    while pos / SR < total:
        w = P.scale_to_rms(P.word(rng, rng.uniform(0.35, 1.1)), speech_db + rng.uniform(-3, 3))
        parts.append(w); sp.append((pos / SR, (pos + len(w)) / SR)); pos += len(w)
        g = np.zeros(int(rng.choice(gaps_choices, p=gap_probs) * SR))
        parts.append(g); gp.append((pos / SR, (pos + len(g)) / SR)); pos += len(g)
    x = np.concatenate(parts)
    t = np.arange(len(x)) / SR
    noise = P.scale_to_rms(pink(rng, len(x)), 0.0)          # unit-ish RMS
    x = x + noise * 10 ** (noise_db_fn(t) / 20)
    return np.clip(x, -1, 1).astype(np.float32), sp, gp


def run(label, make):
    res = {"fixed": [], "adaptive": []}
    n_long = []
    for seed in range(8):
        x, sp, gp = make(seed)
        p = OUT / f"{label.replace(' ', '_')}_{seed}.wav"
        P.write_wav(p, x)
        total = len(x) / SR
        has_gap = any(b - a >= 0.6 for a, b in gp)
        n_long.append(sum(1 for a, b in gp if b - a >= 0.6))
        for k, det in (("fixed", P.ffmpeg_silences(p)), ("adaptive", P.adaptive_silences(x)[0])):
            loss, rec = P.score(det, sp, gp, total)
            res[k].append((loss, rec if has_gap else np.nan))   # no long gap in this clip: recall undefined
    for k, v in res.items():
        a = np.array(v)
        print(f"{label:<34}{k:<10}{a[:,0].mean()*100:>13.1f}{np.nanmean(a[:,1])*100:>18.0f}   (long gaps per clip: {min(n_long)}-{max(n_long)}, clips with none: {sum(1 for n in n_long if n==0)}/8)")


print(f"{'condition':<34}{'method':<10}{'speech cut %':>13}{'long-gap found %':>18}")
gaps, probs = [0.08, 0.15, 0.3, 0.9, 1.6, 2.5], [1 / 6] * 6

# 1) noise steps up 16 dB at t=30 s (generator starts / street noise), speech constant
run("noise steps -52 -> -36 at 30s", lambda s: build(s, -20, lambda t: np.where(t < 30, -52, -36), gaps, probs))
# 2) slow drift upward (-55 -> -33 over the clip)
run("noise drifts -55 -> -33", lambda s: build(s, -20, lambda t: -55 + 22 * t / 60, gaps, probs))
# 3) sparse silence: ~90% of gaps are short, a long gap is rare
run("sparse long gaps (5%)", lambda s: build(s, -20, lambda t: -50 + 0 * t, [0.08, 0.15, 0.3, 1.6], [0.5, 0.3, 0.15, 0.05]))
# 4) very sparse: almost no long gaps at all
run("almost no long gaps (1%)", lambda s: build(s, -20, lambda t: -50 + 0 * t, [0.08, 0.15, 0.3, 1.6], [0.5, 0.3, 0.19, 0.01]))
