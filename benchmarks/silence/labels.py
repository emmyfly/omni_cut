"""
Ground-truth labels: the spans an editor wants KEPT, exported from Audacity (Tracks > Add Label,
then File > Export > Export Labels). One `start<TAB>end<TAB>text` line per span, seconds.

These files are made by hand, so anything malformed raises ValueError with a line number. Silently
skipping a bad line would quietly change what the benchmark measures.
"""
from __future__ import annotations

from pathlib import Path

from .metrics import Interval, merge

# Labels ending a hair past the clip are rounding noise from the editor; further than this is a mistake.
END_TOLERANCE_S = 0.05


def parse_labels(text: str, duration: float | None = None) -> list[Interval]:
    spans: list[Interval] = []
    for n, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip("\r\n")
        if not line.strip():
            continue
        if line.startswith("\\"):  # Audacity's frequency-range line for a spectral label
            continue
        cols = line.split("\t")
        if len(cols) < 2:
            raise ValueError(f"line {n}: expected 'start<TAB>end[<TAB>text]', got {line!r}")
        try:
            start, end = float(cols[0]), float(cols[1])
        except ValueError:
            raise ValueError(f"line {n}: start/end are not numbers: {line!r}") from None
        if start < 0:
            raise ValueError(f"line {n}: negative start ({start})")
        if end <= start:
            kind = "point label (no span)" if end == start else "end before start"
            raise ValueError(f"line {n}: {kind}: {start} -> {end}")
        if duration is not None and end > duration:
            if end - duration > END_TOLERANCE_S:
                raise ValueError(f"line {n}: label ends after the end of the clip ({end} > {duration})")
            end = duration
        spans.append((start, end))
    if not spans:
        raise ValueError("no labels found (an empty file is almost certainly a forgotten export)")
    return merge(spans)


def write_labels(path: str | Path, spans: list[Interval]) -> None:
    Path(path).write_text("".join(f"{a:.6f}\t{b:.6f}\tkeep\n" for a, b in spans))
