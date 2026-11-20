# Silence detection: benchmark plan

**Status:** draft for sign-off. The scoring harness exists and is tested (section 10); it has only been run on synthetic clips. Nothing in the product changes until a method beats the baseline on real, labelled clips.

## 1. What we are actually trying to do

The feature is not "find quiet parts". It is: **remove dead air without clipping a word or a breath, and keep the speaker's rhythm natural.** The costs are not equal:

1. A clipped word is the worst failure (the user hears the edit).
2. Leaving 0.3 s of dead air is a mild annoyance.
3. Squeezing every pause to the same length sounds robotic.

Any metric that treats "silent frames found" as the goal will reward the wrong behaviour.

## 2. What ships today

`apps/worker/src/media/silence_detector.py` runs FFmpeg's `silencedetect` at one fixed absolute level. It has two callers:

- the **analyze task**: -32 dB, 0.6 s, feeding the AI edit proposals (the path real users reach today);
- **`POST /edits/remove-silence`**: threshold and duration come from the request (defaults -30 dB, 0.7 s, threshold allowed from -60 to -10). The editor page imports the client function but never calls it, so this endpoint is API-only for now.

Either way, what counts as silence depends on the recording level and the room's noise, not on the speech in that clip. The harness scores **both** production configurations as baselines, calling the production code itself rather than a copy.

## 3. Premise check on synthetic audio (done)

Scripts: `benchmarks/silence/probe.py`, `stress.py`, `sweep.py` (fixed seeds; they reproduce the numbers below). Audio is synthetic speech-like signal with known gap positions, at 60 s per clip.

| Finding | Evidence |
|---|---|
| A fixed threshold only works in a narrow band of conditions | At -32 dB, long gaps are found in clean/quiet rooms but **0%** once the noise floor is about -40 dBFS RMS or louder. |
| There is no single good fixed value | Best single threshold meets the gate (>=90% of long gaps found, <=2% of speech cut) in **3 of 7** conditions; the shipped -32 dB in **2 of 7**. |
| A quiet speaker is cut as if it were silence | Speech at -34 dBFS with a -32 dB threshold: 3% of speech cut; with a -20 dB threshold, 100% of it. |
| A prototype that sets its thresholds from the clip itself passed the gate in **7 of 7** | Percentile noise-floor / speech-level estimate plus hysteresis (`adaptive_silences` in `probe.py`). |
| **That prototype also fails when the noise floor moves** | Noise stepping up 16 dB mid-clip: ~47% of long gaps found (fixed: 48%). Slow drift: 63% (fixed: 57%). |
| Continuous speech: both methods cut nothing | Correct behaviour, retained as a test case. |

**Why this is weaker evidence than it looks:**
- I designed the data. It has stationary noise and a clearly two-level energy distribution, which favours a percentile method by construction.
- The "works" gate (90% / 2%) was chosen by me after looking at the shape of the results.
- "Speech cut %" counts frames, not words clipped, so it is only a proxy for the failure users hear.
- Not tested at all: music beds, two speakers, breaths, reverb, automatic gain pumping, real accents or languages.
- An early version of my own scoring treated "no long gap in this clip" as 0% recall. I fixed it and re-ran; the other numbers are unaffected.

What it does support: *a fixed absolute threshold is a fragile design*. It does **not** show that the prototype beats anything on real recordings.

## 4. Where a real edge might be, and what is not one

**Not an edge on its own:** adaptive thresholding. It is standard practice, and off-the-shelf VADs exist. I have not checked what the incumbent editors do, so I make no claim about them.

Candidates, in the order I expect them to matter (to be reordered by real data):

1. **Tracking the noise floor** (the failure in section 3). Sliding-window quantile or minimum-statistics tracking, so the threshold follows the room.
2. **Optimal segmentation with explicit costs.** Choose cut points by dynamic programming over frame scores, minimising, per frame, `c_clip * P(speech)` if the frame is cut and `c_air * (1 - P(speech))` if it is kept (with a minimum-run constraint so cuts are not fragmented). The ratio `c_clip / c_air` becomes a user-facing "tightness" control instead of a dB value nobody understands, and the optimum is global, not a per-frame greedy decision.
3. **Cut-point placement and pacing.** Cut at an energy minimum with a short crossfade; keep a target breath room instead of deleting a pause entirely.
4. **Beyond energy.** Harmonicity (autocorrelation) and spectral features to separate speech from music beds and steady hum. Energy alone cannot do this.

Codecs and muxing stay with FFmpeg. "Own" means the decision layer, written in numpy on decoded audio.

## 5. Data

| Tier | What | Status |
|---|---|---|
| T1 synthetic | Known truth, controlled noise. Tests logic, not realism. | Done |
| **T2 real, hand-labelled** | **The one that decides anything.** 15 to 20 clips, 30 to 90 s each. | **Needs you** |
| T3 public sets | Only if licensing is checked and T2 turns out too small. | Deferred |

**T2 coverage:** quiet room, noisy room (street or generator), phone mic, laptop mic, a music bed under speech, two speakers, continuous speech with almost no gaps. Include the languages and accents you actually target (Nigerian English, Pidgin, Yoruba, Igbo, Hausa), with at least a few clips each.

**Labelling protocol:** mark **keep** spans (words, breaths, deliberate pauses) and let everything else be **cuttable**. This records editor intent, not acoustic silence. My estimate is roughly 1 to 2 hours for 20 clips with Audacity label tracks; I will provide a script to convert them. Clips and labels stay in `benchmarks/silence/data/`, which is gitignored, because they are your (or someone's) voice.

20 clips will only detect large differences, so results are reported per clip with bootstrap intervals, never as one average.

## 6. Metrics

| Metric | Why |
|---|---|
| **Word-clip events** per minute: a detected cut overlapping a keep span by more than 30 ms | Closest proxy for the failure users hear. Primary gate. |
| Speech-cut fraction (frames) | Secondary, continuity with the probe. |
| Dead-air removed: fraction of cuttable time covered | Benefit side. |
| Boundary error (ms) at each cut | Placement quality. |
| Continuous-speech behaviour: must cut ~nothing | Guards against over-eager methods. |
| Recall as a function of noise floor | Shows robustness, not just a mean. |
| Runtime (x real time) | Must not add noticeably to analysis. |

**Gate to ship (proposed, to be agreed before seeing real data):** no more word-clip events than the baseline on any noise class, and strictly more dead air removed on the classes where the baseline fails.

**Known flaw in that gate, found by running the harness on synthetic clips:** where the baseline cuts nothing (for example `noisy`), it clips zero words, so *any* method that removes dead air would "fail". Doing nothing is not a safe baseline. A better gate compares on the cost model (`c_clip * speech cut + c_air * air left`) or sets an absolute budget on word-clip events per minute (say 0.5; the number is yours to choose) plus a minimum share of dead air removed. I have not picked one; it needs your call before real results are seen.

## 7. Baselines (so we do not beat a strawman)

1. Shipped setting (-32 dB, 0.6 s).
2. **Best single fixed threshold chosen per dataset (oracle).** The new method must beat this, not only the shipped default. The probe so far compared only against 1.
3. Reference VAD (WebRTC VAD or Silero) as a ceiling check. Benchmark-only, in a separate requirements file, never shipped, so it does not conflict with avoiding black boxes in the product.

## 8. Rollout

- New method behind a switch (`method=ffmpeg|adaptive`), default unchanged.
- Optional shadow mode: run both on real analyses and store only the disagreement statistics (no audio), to collect real-world evidence without labelling.
- Switch the default only after the gate in section 6 passes on T2.

## 9. Steps and stop rule

| Step | Who | Output |
|---|---|---|
| A. Approve this plan; collect and label T2 | You | Labelled clips |
| B. Harness: load clips, score the three baselines | Me | Baseline numbers on real data |
| C. Noise-floor tracking vs baselines | Me | Report with intervals |
| D. DP segmentation with cost ratio | Me | Report |
| E. Integrate behind the switch | Me | Small commits, tests first |

**Stop rule:** if no method beats the oracle fixed threshold on T2 by a clear margin, this is not the bottleneck. Record that and move to the next candidate (bandwidth-aware export, beat-snapped cuts) instead of polishing a result that does not hold.

## 10. The harness (step B, built; real data pending)

`python -m benchmarks.silence.harness --data benchmarks/silence/data` (or `--synthetic` for a self-check). Code: `benchmarks/silence/{metrics,labels,harness}.py`; tests in `benchmarks/silence/tests/` run in CI.

- Scores four methods per clip: the production detector as the analyze task calls it, the production detector at the endpoint defaults, the oracle best-single-fixed-threshold (chosen by the cost model, so it flatters the baseline), and the adaptive prototype. The production baselines call the production code, not a copy.
- Reports per clip and per noise class with bootstrap intervals over clips. A missing, empty or malformed label file stops the run with the file name, never a silent skip.
- Runtime includes decoding for every method (an early version flattered the numpy method by leaving it out).
- Tests were mutation-checked: five metric mutations and four harness mutations are caught. One mutation initially survived (clipping in `complement`), which exposed a missing test; it is now covered.

**What the first synthetic run showed (12 clips, 6 classes, 2 per class; intervals this narrow mean little):**

| | word clips/min | dead air removed |
|---|---|---|
| production (-32 dB, 0.6 s) | 0.47 | 60% |
| production endpoint defaults (-30 dB, 0.7 s) | 2.35 | 62% |
| oracle best fixed (-28 dB) | 2.83 | 79% |
| adaptive prototype | 0.23 | 100% |

Two things worth holding on to: the oracle fixed threshold removes more dead air than the shipped one but clips *more* words, so a tuned threshold is a trade, not an improvement; and the prototype is not free either (1.4 word clips/min in `noisy`, where the shipped setting removes nothing). Real clips decide whether either number survives.

## 11. Decisions needed from you

1. Is "remove dead air without clipping words" the real pain, or is something else about silence tools what annoys creators (pacing, music, multiple speakers)? This plan assumes the first.
2. Can you provide T2 (or enough raw clips for me to propose a labelling list)?
3. OK to use a reference VAD for benchmarking only?
4. Which gate (section 6): a cost-model comparison, or an absolute word-clip budget plus a minimum share of dead air removed?
