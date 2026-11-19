import os
import json
import math
import subprocess  # only for subprocess.CalledProcessError; processes start via process_runner
import logging
from typing import Dict, Any, List

from apps.worker.src.media.errors import FFmpegError, FFmpegTimeout  # noqa: F401  (re-exported)
from apps.worker.src.media.process_runner import (
    run_process,
    PROBE_TIMEOUT,
    THUMBNAIL_TIMEOUT,
    WAVEFORM_TIMEOUT,
    PROXY_TIMEOUT,
)

logger = logging.getLogger(__name__)


class FFmpegEngine:
    @staticmethod
    def inspect(file_path: str) -> Dict[str, Any]:
        """Run ffprobe to extract technical metadata."""
        if not os.path.exists(file_path):
            raise FFmpegError(f"File not found for inspection: {file_path}")

        cmd = [
            "ffprobe",
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            file_path
        ]
        try:
            result = run_process(cmd, timeout=PROBE_TIMEOUT, text=True)
            probe_data = json.loads(result.stdout)
        except subprocess.CalledProcessError as e:
            logger.error(f"ffprobe failed: {e.stderr}")
            raise FFmpegError(f"ffprobe inspection failed: {e.stderr}")
        except json.JSONDecodeError as e:
            raise FFmpegError(f"Failed to parse ffprobe JSON output: {e}")

        # Extract primary video and audio streams
        video_stream = next((s for s in probe_data.get("streams", []) if s.get("codec_type") == "video"), None)
        audio_stream = next((s for s in probe_data.get("streams", []) if s.get("codec_type") == "audio"), None)
        format_info = probe_data.get("format", {})

        duration = float(format_info.get("duration", 0.0))
        if duration == 0.0 and video_stream:
            duration = float(video_stream.get("duration", 0.0))

        fps = 30.0
        if video_stream and "r_frame_rate" in video_stream:
            parts = video_stream["r_frame_rate"].split("/")
            if len(parts) == 2 and float(parts[1]) > 0:
                fps = round(float(parts[0]) / float(parts[1]), 2)

        return {
            "duration": round(duration, 3),
            "width": int(video_stream.get("width", 0)) if video_stream else None,
            "height": int(video_stream.get("height", 0)) if video_stream else None,
            "fps": fps,
            "video_codec": video_stream.get("codec_name") if video_stream else None,
            "audio_codec": audio_stream.get("codec_name") if audio_stream else None,
            "audio_sample_rate": int(audio_stream.get("sample_rate", 44100)) if audio_stream else None,
            "bitrate": int(format_info.get("bit_rate", 0)),
            "raw_probe": probe_data
        }

    @staticmethod
    def generate_thumbnail(input_path: str, output_path: str, timestamp_seconds: float = 0.5) -> str:
        """
        Extract a single high-quality JPEG thumbnail frame from the video at specified timestamp.
        """
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        info = FFmpegEngine.inspect(input_path)
        duration = info.get("duration", 0.0)
        seek_time = min(timestamp_seconds, max(0.0, duration / 2.0))

        cmd = [
            "ffmpeg",
            "-y",
            "-ss", str(seek_time),
            "-i", input_path,
            "-vframes", "1",
            "-q:v", "2",
            "-vf", "scale=640:-1",
            output_path
        ]
        try:
            logger.info(f"Extracting thumbnail: {' '.join(cmd)}")
            run_process(cmd, timeout=THUMBNAIL_TIMEOUT)
            return output_path
        except subprocess.CalledProcessError as e:
            logger.error(f"Thumbnail extraction failed: {e.stderr.decode() if e.stderr else str(e)}")
            raise FFmpegError(f"Thumbnail extraction failed: {e.stderr.decode() if e.stderr else str(e)}")

    @staticmethod
    def generate_proxy(input_path: str, output_path: str, target_height: int = 720) -> str:
        """
        Generate lightweight fast-scrub proxy video:
        - 720p height, preserving aspect ratio (-2:720)
        - H.264 veryfast preset
        - Short GOP (Group of Pictures) interval (-g 15) for responsive scrubbing
        """
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        cmd = [
            "ffmpeg",
            "-y",
            "-i", input_path,
            "-vf", f"scale=-2:{target_height}",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "26",
            "-g", "15",
            "-keyint_min", "15",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            output_path
        ]
        try:
            logger.info(f"Generating proxy: {' '.join(cmd)}")
            run_process(cmd, timeout=PROXY_TIMEOUT)
            return output_path
        except subprocess.CalledProcessError as e:
            logger.error(f"Proxy generation failed: {e.stderr.decode() if e.stderr else str(e)}")
            raise FFmpegError(f"Proxy generation failed: {e.stderr.decode() if e.stderr else str(e)}")

    @staticmethod
    def extract_waveform_peaks(input_path: str, output_json_path: str, points_per_second: int = 50) -> Dict[str, Any]:
        """
        Extract normalized audio peak envelope from input media for fast browser timeline display.
        """
        os.makedirs(os.path.dirname(output_json_path), exist_ok=True)
        # First inspect to get duration
        info = FFmpegEngine.inspect(input_path)
        duration = info.get("duration", 1.0)
        total_points = max(10, int(duration * points_per_second))

        # Dump downsampled mono 8kHz 16-bit raw PCM
        raw_pcm_cmd = [
            "ffmpeg",
            "-y",
            "-i", input_path,
            "-vn",
            "-ac", "1",
            "-ar", "8000",
            "-f", "s16le",
            "-"
        ]
        try:
            proc = run_process(raw_pcm_cmd, timeout=WAVEFORM_TIMEOUT)
            raw_bytes = proc.stdout
        except subprocess.CalledProcessError as e:
            # If no audio track present, return zeroed flat peaks
            flat_peaks = [0.0] * total_points
            data = {"peaks": flat_peaks, "duration": duration, "points_per_second": points_per_second}
            with open(output_json_path, "w") as f:
                json.dump(data, f)
            return data

        import numpy as np
        if len(raw_bytes) >= 2:
            audio_samples = np.frombuffer(raw_bytes, dtype=np.int16)
            # Divide into chunks
            chunk_size = max(1, len(audio_samples) // total_points)
            peaks: List[float] = []
            for i in range(0, len(audio_samples), chunk_size):
                chunk = audio_samples[i:i + chunk_size]
                if len(chunk) > 0:
                    peak = float(np.max(np.abs(chunk))) / 32768.0
                    peaks.append(round(min(1.0, peak), 3))
            
            # Ensure peaks matches target size
            if len(peaks) > total_points:
                peaks = peaks[:total_points]
            elif len(peaks) < total_points:
                peaks.extend([0.0] * (total_points - len(peaks)))
        else:
            peaks = [0.0] * total_points

        waveform_payload = {
            "peaks": peaks,
            "duration": duration,
            "points_per_second": points_per_second
        }

        with open(output_json_path, "w") as f:
            json.dump(waveform_payload, f)

        return waveform_payload

