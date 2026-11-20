"""Is there ONE fixed threshold that works across all the synthetic conditions? (strawman check)"""
import sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
import probe as P

OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
conds = [("clean -20/-62", -20, -62), ("quiet room -20/-48", -20, -48), ("room -20/-40", -20, -40),
         ("cafe -20/-30", -20, -30), ("very noisy -20/-24", -20, -24),
         ("quiet spk -34/-52", -34, -52), ("quiet spk noisy -34/-42", -34, -42)]
thrs = [-55, -50, -45, -40, -35, -32, -28, -24, -20, -16]
clips = {}
for label, s, n in conds:
    clips[label] = []
    for seed in range(3):
        x, ts, tg = P.make_clip(seed, s, n)
        p = OUT / f"{abs(s)}_{abs(n)}_{seed}.wav"; P.write_wav(p, x)
        clips[label].append((p, x, ts, tg, len(x) / P.SR))

print(f"{'condition':<26}" + "".join(f"{t:>7}" for t in thrs) + f"{'adaptive':>10}")
print("cell = long-gap found % / speech cut %   (thresholds in dB)")
table = {}
for label, *_ in conds:
    cells = []
    for t in thrs:
        r = np.array([P.score(P.ffmpeg_silences(p, t), ts, tg, tot) for p, x, ts, tg, tot in clips[label]])
        cells.append((r[:, 1].mean() * 100, r[:, 0].mean() * 100))
    r = np.array([P.score(P.adaptive_silences(x)[0], ts, tg, tot) for p, x, ts, tg, tot in clips[label]])
    ad = (r[:, 1].mean() * 100, r[:, 0].mean() * 100)
    table[label] = (cells, ad)
    print(f"{label:<26}" + "".join(f"{f'{a:.0f}/{b:.0f}':>7}" for a, b in cells) + f"{f'{ad[0]:.0f}/{ad[1]:.0f}':>10}")

# a threshold "works" in a condition if it finds >=90% of long gaps while cutting <=2% of speech
print("\nthreshold that works (>=90% gaps found, <=2% speech cut) in how many of the 7 conditions:")
for i, t in enumerate(thrs):
    ok = sum(1 for lab in table if table[lab][0][i][0] >= 90 and table[lab][0][i][1] <= 2)
    print(f"  {t:>4} dB: {ok}/7")
ok = sum(1 for lab in table if table[lab][1][0] >= 90 and table[lab][1][1] <= 2)
print(f"  adaptive: {ok}/7")
