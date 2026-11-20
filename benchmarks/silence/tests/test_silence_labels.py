"""
Label files are hand-made, so malformed ones must fail loudly with a line number, never be skipped.
Format: Audacity's "Export Labels" text, one `start<TAB>end<TAB>text` line per keep span.
"""
import pytest

from benchmarks.silence import labels as L


def test_parses_audacity_export():
    text = "1.000000\t2.500000\tkeep\n4.250000\t5.000000\tkeep\n"
    assert L.parse_labels(text) == [(1.0, 2.5), (4.25, 5.0)]


def test_text_column_is_optional_and_blank_lines_are_ignored():
    assert L.parse_labels("\n1.0\t2.0\n\n3.0\t4.0\tword\n") == [(1.0, 2.0), (3.0, 4.0)]


def test_audacity_spectral_selection_lines_are_ignored():
    # Audacity writes "\<freq-low>\t<freq-high>" lines after labels that have a frequency range
    assert L.parse_labels("1.0\t2.0\tkeep\n\\\t200.0\t3000.0\n") == [(1.0, 2.0)]


def test_unsorted_and_overlapping_labels_are_returned_merged():
    assert L.parse_labels("4\t5\tb\n1\t3\ta\n2\t3.5\tc\n") == [(1.0, 3.5), (4.0, 5.0)]


@pytest.mark.parametrize(
    "text, fragment",
    [
        ("1.0\t1.0\tpoint\n", "line 1"),                  # Audacity point label: no span to keep
        ("2.0\t1.0\tbackwards\n", "line 1"),
        ("-0.5\t1.0\tneg\n", "line 1"),
        ("1.0\tabc\tx\n", "line 1"),
        ("1.0\t2.0\tok\nonly-one-column\n", "line 2"),
        ("", "no labels"),                                   # almost certainly a forgotten export
        ("\n\n", "no labels"),
    ],
)
def test_malformed_labels_raise_with_the_line_number(text, fragment):
    with pytest.raises(ValueError, match=fragment):
        L.parse_labels(text)


def test_a_label_far_past_the_end_of_the_clip_is_an_error_but_rounding_is_tolerated():
    with pytest.raises(ValueError, match="after the end"):
        L.parse_labels("1.0\t9.0\tkeep\n", duration=6.0)
    assert L.parse_labels("1.0\t6.03\tkeep\n", duration=6.0) == [(1.0, 6.0)]  # 30 ms over: clipped, not rejected


def test_write_then_parse_round_trips(tmp_path):
    spans = [(0.25, 1.5), (3.0, 4.125)]
    p = tmp_path / "x.labels.txt"
    L.write_labels(p, spans)
    assert L.parse_labels(p.read_text()) == spans
