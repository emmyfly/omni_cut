"""
"Light" exports: what the API does when no export worker is running and the render has to happen on the
small shared server (Render free tier: 512 MB for everything, about a tenth of a CPU core).

Measured with the normal settings (preset fast, 4 encoder threads): FFmpeg alone peaked at ~580 MB for
1080p, more than the whole server has, and a live 10 s 720p export took ~95 s. With decoding and filtering
single-threaded, 2 encoder threads, a 10-frame look-ahead and preset veryfast, 720p peaked at ~220 MB and
encoded about twice as fast. The price is a somewhat bigger file for the same quality.
So without a worker: at most 720p (short side), at most MAX_SECONDS long, and these encoder settings.
"""
from typing import List, Tuple

MAX_SHORT_SIDE = 720
MAX_SECONDS = 120.0

ENCODER_THREADS = 2
LOOKAHEAD_FRAMES = 10
_PRESETS_FASTEST_FIRST = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow", "placebo"]
SLOWEST_PRESET = "veryfast"


def clamp_dimensions(width: int, height: int) -> Tuple[int, int]:
    """Scale (width, height) down so the short side is at most MAX_SHORT_SIDE, keeping shape; even numbers."""
    short = min(width, height)
    if short <= MAX_SHORT_SIDE:
        return width, height
    k = MAX_SHORT_SIDE / short
    even = lambda v: max(2, int(round(v * k / 2)) * 2)
    return even(width), even(height)


def light_preset(requested: str) -> str:
    """Keep a faster preset if one was asked for; otherwise cap at SLOWEST_PRESET."""
    order = _PRESETS_FASTEST_FIRST
    if requested in order and order.index(requested) <= order.index(SLOWEST_PRESET):
        return requested
    return SLOWEST_PRESET


def too_long_message() -> str:
    minutes = int(MAX_SECONDS // 60)
    return (f"Exports longer than {minutes} minutes need the export worker, which is offline right now. "
            f"Export a shorter part, or try again later.")


def decoder_args() -> List[str]:
    """Placed before each -i: single-threaded decoding (frame threads hold many full frames in memory)."""
    return ["-threads", "1"]
