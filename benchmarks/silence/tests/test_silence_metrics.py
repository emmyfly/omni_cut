"""
Metric definitions, checked against answers worked out by hand.

Fixture used throughout: 6 s clip, speech ("keep") at 1-2 s and 4-5 s, so the cuttable gaps are
(0,1) 1 s, (2,4) 2 s and (5,6) 1 s: 4 s of dead air in total, 2 s of speech.
"""
import math

import pytest

from benchmarks.silence import metrics as M

KEEP = [(1.0, 2.0), (4.0, 5.0)]
TOTAL = 6.0


def test_merge_sorts_and_joins_overlapping_and_touching_intervals():
    assert M.merge([(4, 5), (1, 2), (2, 3), (2.5, 3.5)]) == [(1, 3.5), (4, 5)]
    assert M.merge([]) == []


def test_complement_gives_the_gaps_and_clips_to_the_clip():
    assert M.complement(KEEP, TOTAL) == [(0.0, 1.0), (2.0, 4.0), (5.0, 6.0)]
    assert M.complement([(-1, 2), (5, 9)], TOTAL) == [(2.0, 5.0)]  # spans outside the clip are clipped
    assert M.complement([], TOTAL) == [(0.0, TOTAL)]
    # a span wholly outside the clip must not leak a gap that extends past the end of the clip
    assert M.complement([(7.0, 8.0)], TOTAL) == [(0.0, TOTAL)]


def test_a_clean_cut_inside_a_gap_clips_nothing():
    cuts = [(2.1, 3.9)]
    assert M.word_clip_events(cuts, KEEP) == 0
    assert M.speech_cut_fraction(cuts, KEEP) == 0.0
    assert M.dead_air_removed(cuts, KEEP, TOTAL, min_gap=0.6) == pytest.approx(1.8 / 4.0)


def test_a_cut_into_both_neighbouring_words_is_two_clip_events():
    cuts = [(1.9, 4.1)]  # 0.1 s into the word before and 0.1 s into the word after
    assert M.word_clip_events(cuts, KEEP) == 2
    assert M.speech_cut_fraction(cuts, KEEP) == pytest.approx(0.2 / 2.0)


def test_one_cut_spanning_a_whole_word_counts_each_word_it_damages():
    assert M.word_clip_events([(0.5, 4.5)], KEEP) == 2


def test_a_sliver_of_overlap_is_not_a_clip_event_but_still_counts_as_speech_cut():
    cuts = [(1.98, 4.0)]  # 20 ms into the word: below the 30 ms tolerance
    assert M.word_clip_events(cuts, KEEP) == 0
    assert M.speech_cut_fraction(cuts, KEEP) == pytest.approx(0.02 / 2.0)
    assert M.word_clip_events([(1.95, 4.0)], KEEP) == 1  # 50 ms: an event


def test_touching_labels_are_one_continuous_run_of_speech():
    keep = [(1.0, 2.0), (2.0, 3.0)]
    assert M.word_clip_events([(1.5, 2.5)], keep) == 1  # one run, damaged once


def test_gaps_shorter_than_min_gap_do_not_count_as_dead_air():
    keep = [(1.0, 2.0), (2.3, 3.0)]  # gaps: (0,1) 1.0 s, (2,2.3) 0.3 s, (3,3.5) 0.5 s
    cuts = [(0.0, 1.0)]
    assert M.dead_air_removed(cuts, keep, 3.5, min_gap=0.6) == pytest.approx(1.0)  # only (0,1) qualifies
    assert M.dead_air_removed(cuts, keep, 3.5, min_gap=0.25) == pytest.approx(1.0 / 1.8)


def test_dead_air_removed_is_undefined_when_there_is_no_qualifying_gap():
    # continuous speech: the right answer is "cut nothing", and recall is not a meaningful number
    assert M.dead_air_removed([], [(0.2, 3.0)], 3.2, min_gap=0.6) is None


def test_no_cuts_means_no_damage_and_no_benefit():
    assert M.word_clip_events([], KEEP) == 0
    assert M.speech_cut_fraction([], KEEP) == 0.0
    assert M.dead_air_removed([], KEEP, TOTAL, min_gap=0.6) == 0.0


def test_air_left_reports_signed_boundary_error_per_gap_side():
    # positive = air left standing next to the cut, negative = the cut ate into speech
    assert M.air_left_ms([(2.1, 3.9)], KEEP, TOTAL, min_gap=0.6) == pytest.approx([100.0, 100.0])
    assert M.air_left_ms([(1.9, 4.1)], KEEP, TOTAL, min_gap=0.6) == pytest.approx([-100.0, -100.0])
    assert M.air_left_ms([], KEEP, TOTAL, min_gap=0.6) == []  # missed gaps give no boundary to measure


def test_cost_weights_a_clipped_second_far_above_a_second_of_air_left():
    # 4 s of dead air exists; cutting it all leaves 0 s of air, cutting nothing leaves 4 s
    assert M.cost([], KEEP, TOTAL, min_gap=0.6, clip_cost_ratio=10) == pytest.approx(4.0)
    assert M.cost([(2.0, 4.0)], KEEP, TOTAL, min_gap=0.6, clip_cost_ratio=10) == pytest.approx(2.0)
    # a 1 s cut into speech costs 10 s-equivalents but also removes 2 s of air
    over = M.cost([(1.0, 4.0)], KEEP, TOTAL, min_gap=0.6, clip_cost_ratio=10)  # eats the whole first word
    assert over == pytest.approx(10 * 1.0 + (4.0 - 2.0))


def test_bootstrap_ci_is_deterministic_and_brackets_the_mean():
    vals = [0.0, 1.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0]
    a = M.bootstrap_ci(vals, seed=7)
    assert a == M.bootstrap_ci(vals, seed=7)
    mean, lo, hi = a
    assert mean == pytest.approx(0.625)
    assert lo <= mean <= hi and lo < hi


def test_bootstrap_ci_ignores_missing_values_and_refuses_to_invent_an_interval():
    mean, lo, hi = M.bootstrap_ci([1.0, None, float("nan"), 1.0, 1.0])
    assert (mean, lo, hi) == (1.0, 1.0, 1.0)
    mean, lo, hi = M.bootstrap_ci([0.4])  # one clip: a mean, but no honest interval
    assert mean == 0.4 and math.isnan(lo) and math.isnan(hi)
    assert all(math.isnan(x) for x in M.bootstrap_ci([]))
    assert all(math.isnan(x) for x in M.bootstrap_ci([None, float("nan")]))
