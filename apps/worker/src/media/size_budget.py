"""
Bit budget for a "fit this size" export.

Given a target file size and a duration, split the bits between video and audio and leave headroom for
the MP4 container, so x264 2-pass can aim at a bitrate that lands under the size. The render engine then
checks the real file and retries smaller if it still overshoots (see FFmpegRenderEngine).

Benchmark that motivated this (docs/benchmarks/, Sintel and Big Buck Bunny trailers): a single-pass
bitrate export missed the size by -15% to +8%; x264 2-pass landed within about -3% to +2.5%.
"""
from dataclasses import dataclass

CONTAINER_HEADROOM = 0.96   # keep 4% of the budget for MP4 overhead and rate-control error
MIN_VIDEO_KBPS = 64         # below this, video is not worth delivering
MIN_AUDIO_KBPS = 32         # AAC below this is unpleasant for speech
MAX_AUDIO_SHARE = 0.15      # when the budget is tight, audio may take at most this share


class SizeBudgetError(ValueError):
    """The requested size cannot be met (or the inputs make no sense). The message is user-facing."""


@dataclass(frozen=True)
class SizePlan:
    video_kbps: int
    audio_kbps: int


def minimum_size_bytes(duration_seconds: float) -> int:
    """Smallest file that still gets the minimum video and audio bitrates."""
    usable_kbps = MIN_VIDEO_KBPS + MIN_AUDIO_KBPS
    return int(usable_kbps / CONTAINER_HEADROOM * 1000 / 8 * duration_seconds) + 1


def plan_size_budget(target_bytes: int, duration_seconds: float, requested_audio_kbps: int) -> SizePlan:
    if target_bytes <= 0:
        raise SizeBudgetError("The target size must be greater than zero.")
    if duration_seconds <= 0:
        raise SizeBudgetError("Cannot size an export with no duration.")
    usable_kbps = target_bytes * 8 / 1000 / duration_seconds * CONTAINER_HEADROOM
    audio = int(min(requested_audio_kbps, max(MIN_AUDIO_KBPS, usable_kbps * MAX_AUDIO_SHARE)))
    video = int(usable_kbps - audio)
    if video < MIN_VIDEO_KBPS:
        smallest = minimum_size_bytes(duration_seconds) / 1_000_000
        raise SizeBudgetError(
            f"{target_bytes / 1_000_000:.2f} MB is too small for {duration_seconds:.0f} s of video. "
            f"The smallest size that still looks watchable is about {smallest:.1f} MB."
        )
    return SizePlan(video_kbps=video, audio_kbps=audio)
