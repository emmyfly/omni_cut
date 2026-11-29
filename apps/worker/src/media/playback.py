"""
Whether an uploaded video can be played in the editor as it is, without a lower-resolution proxy copy.

Making a proxy re-encodes the whole video. On a small server that takes many minutes (a 2-minute phone
clip took about 66 s on one full CPU core), and while it runs the upload sits on "processing". Most phone
and social-media uploads are already H.264 in an MP4 at a modest size and bitrate, which every browser
plays smoothly, so the proxy buys nothing for them. We only make one when the original would be hard
or impossible for a browser to play: other codecs (e.g. HEVC from iPhones), 10-bit or 4:2:2 colour,
very large frames, very high bitrates, containers Safari will not open, or sound browsers cannot play
(e.g. AMR in phone .3gp files).
"""
from typing import Any, Dict, Optional

MAX_SHORT_SIDE = 1080            # up to 1080p (either orientation)
MAX_BITRATE_BPS = 20_000_000     # phone 1080p is typically 10-20 Mbps
PLAYABLE_PIX_FMTS = {"yuv420p", "yuvj420p"}
PLAYABLE_CONTAINERS = ("mp4", "mov")   # ffprobe reports MP4/MOV (and 3GP) as "mov,mp4,m4a,3gp,3g2,mj2"
# Sound every browser plays. Phone .3gp files often carry AMR sound, which none do.
PLAYABLE_AUDIO = {"aac", "mp3", "opus"}


def _video_stream(probe_info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    streams = (probe_info.get("raw_probe") or {}).get("streams") or []
    return next((s for s in streams if s.get("codec_type") == "video"), None)


def browser_can_play_directly(probe_info: Dict[str, Any]) -> bool:
    """True if the original file is fine to play in the editor, so no proxy is needed."""
    if not probe_info.get("video_codec"):
        return True                                   # audio only: a video proxy is meaningless
    if probe_info.get("video_codec") != "h264":
        return False
    stream = _video_stream(probe_info) or {}
    if stream.get("pix_fmt") not in PLAYABLE_PIX_FMTS:
        return False
    w, h = probe_info.get("width") or 0, probe_info.get("height") or 0
    if not w or not h or min(w, h) > MAX_SHORT_SIDE:
        return False
    if (probe_info.get("bitrate") or 0) > MAX_BITRATE_BPS:
        return False
    audio = probe_info.get("audio_codec")
    if audio and audio not in PLAYABLE_AUDIO:
        return False
    container = ((probe_info.get("raw_probe") or {}).get("format") or {}).get("format_name") or ""
    return any(c in container.split(",") for c in PLAYABLE_CONTAINERS)
