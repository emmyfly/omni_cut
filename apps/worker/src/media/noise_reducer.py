import os
import subprocess  # only for subprocess.CalledProcessError; processes start via process_runner
import logging
from typing import Dict, Any
from apps.worker.src.media.ffmpeg_builder import FFmpegError, FFmpegEngine
from apps.worker.src.media.process_runner import run_process, DENOISE_TIMEOUT

logger = logging.getLogger(__name__)


class NoiseReducer:
    """
    Audio noise reduction engine using FFmpeg's adaptive FFT denoising (afftdn)
    and high-pass filtering to remove low-frequency rumble and background hiss.
    """

    @staticmethod
    def reduce_noise(
        input_file_path: str,
        output_file_path: str,
        noise_reduction_db: float = 12.0,
        noise_floor_db: float = -50.0,
        highpass_freq: float = 80.0
    ) -> Dict[str, Any]:
        """
        Processes audio in input_file_path to reduce steady background noise.
        If input has video, video is copied directly without re-encoding.
        """
        if not os.path.exists(input_file_path):
            raise FFmpegError(f"Input file not found: {input_file_path}")

        os.makedirs(os.path.dirname(output_file_path), exist_ok=True)

        # Construct afftdn filter graph
        # nr: noise reduction in dB (0.01 to 97.0)
        # nf: noise floor in dB (-80 to -20)
        nr = max(0.01, min(40.0, noise_reduction_db))
        nf = max(-80.0, min(-20.0, noise_floor_db))
        hp = max(20.0, min(500.0, highpass_freq))

        audio_filter = f"highpass=f={hp},afftdn=nr={nr}:nf={nf}:tn=1"

        cmd = [
            "ffmpeg", "-y",
            "-i", input_file_path,
            "-c:v", "copy",
            "-filter:a", audio_filter,
            "-c:a", "aac",
            "-b:a", "192k",
            "-movflags", "+faststart",
            output_file_path
        ]

        logger.info(f"Running audio noise reduction: {' '.join(cmd)}")
        try:
            run_process(cmd, timeout=DENOISE_TIMEOUT)
        except subprocess.CalledProcessError as e:
            err = e.stderr.decode("utf-8", errors="ignore") if e.stderr else str(e)
            logger.error(f"Noise reduction failed: {err}")
            raise FFmpegError(f"Noise reduction failed: {err[:300]}")

        return FFmpegEngine.inspect(output_file_path)

