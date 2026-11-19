class FFmpegError(Exception):
    """An FFmpeg/ffprobe invocation failed."""


class FFmpegTimeout(FFmpegError):
    """An external process exceeded its time limit and was killed."""


class ProcessCancelled(Exception):
    """An external process was stopped because the caller asked to cancel it."""
