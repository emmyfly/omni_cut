import os
import re
import subprocess  # only for subprocess.CalledProcessError; processes start via process_runner
import logging
from typing import List, Dict, Any
from apps.worker.src.media.ffmpeg_builder import FFmpegError
from apps.worker.src.media.process_runner import run_process, ANALYSIS_TIMEOUT

logger = logging.getLogger(__name__)


class SilenceDetector:
    @staticmethod
    def detect_silence(
        file_path: str,
        noise_threshold_db: float = -30.0,
        min_silence_duration: float = 0.7
    ) -> List[Dict[str, float]]:
        """
        Detects silent intervals in media using FFmpeg's silencedetect filter.
        Returns a list of dicts: [{'start': 1.2, 'end': 3.1, 'duration': 1.9}, ...]
        """
        if not os.path.exists(file_path):
            raise FFmpegError(f"File not found: {file_path}")

        cmd = [
            "ffmpeg",
            "-i", file_path,
            "-af", f"silencedetect=noise={noise_threshold_db}dB:d={min_silence_duration}",
            "-f", "null",
            "-"
        ]

        try:
            result = run_process(cmd, timeout=ANALYSIS_TIMEOUT, text=True, capture_stdout=False)
            output = result.stderr
        except subprocess.CalledProcessError as e:
            output = e.stderr or ""

        # Parse FFmpeg silencedetect logs
        # Example output:
        # [silencedetect @ 0x...] silence_start: 2.45
        # [silencedetect @ 0x...] silence_end: 4.12 | silence_duration: 1.67
        silence_intervals: List[Dict[str, float]] = []
        current_start: float | None = None

        start_pattern = re.compile(r"silence_start:\s*([0-9.]+)")
        end_pattern = re.compile(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)")

        for line in output.splitlines():
            start_match = start_pattern.search(line)
            if start_match:
                current_start = float(start_match.group(1))

            end_match = end_pattern.search(line)
            if end_match:
                end_time = float(end_match.group(1))
                duration = float(end_match.group(2))
                start_time = current_start if current_start is not None else max(0.0, end_time - duration)
                
                silence_intervals.append({
                    "start": round(start_time, 3),
                    "end": round(end_time, 3),
                    "duration": round(duration, 3)
                })
                current_start = None

        logger.info(f"Detected {len(silence_intervals)} silence intervals in {file_path}")
        return silence_intervals

