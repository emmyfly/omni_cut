import os
import re
import subprocess  # only for subprocess.CalledProcessError; processes start via process_runner
import logging
from typing import List, Dict, Any, Optional

from apps.worker.src.media.process_runner import run_process, PROBE_TIMEOUT, ANALYSIS_TIMEOUT, KEYFRAME_TIMEOUT

logger = logging.getLogger(__name__)


class SceneDetector:
    """
    Detects scene and shot boundaries in video using FFmpeg's scene score filter,
    extracts representative keyframes, and compiles visual scene descriptions.
    """

    @staticmethod
    def detect_scenes(
        video_path: str,
        threshold: float = 0.3,
        min_scene_duration: float = 0.5
    ) -> List[Dict[str, Any]]:
        """
        Runs FFmpeg's scene detection filter.
        Returns a list of detected scenes with timestamps and boundary scores:
        [
            {"scene_index": 0, "start": 0.0, "end": 4.2, "duration": 4.2, "score": 0.45},
            ...
        ]
        """
        if not os.path.exists(video_path):
            raise FileNotFoundError(f"Video file not found: {video_path}")

        # Probe video duration first
        probe_cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            video_path
        ]
        try:
            p_res = run_process(probe_cmd, timeout=PROBE_TIMEOUT, text=True)
            total_duration = float(p_res.stdout.strip() or 0.0)
        except Exception as e:
            logger.warning(f"Failed to probe duration for {video_path}: {e}")
            total_duration = 0.0

        # Execute FFmpeg scene change filter
        cmd = [
            "ffmpeg",
            "-i", video_path,
            "-filter_complex", f"select='gt(scene,{threshold})',metadata=print:file=-",
            "-f", "null",
            "-"
        ]

        try:
            result = run_process(cmd, timeout=ANALYSIS_TIMEOUT, text=True)
            output = result.stdout or ""
        except subprocess.CalledProcessError as e:
            output = e.stdout or e.stderr or ""

        # Parse scene cuts from stdout
        # Format example:
        # frame:0    pts:2000000 pts_time:2
        # lavfi.scene_score=0.400000
        cut_points: List[Dict[str, float]] = []
        pts_time_pattern = re.compile(r"pts_time:([0-9.]+)")
        score_pattern = re.compile(r"lavfi\.scene_score=([0-9.]+)")

        current_time = None
        for line in output.splitlines():
            t_match = pts_time_pattern.search(line)
            if t_match:
                current_time = float(t_match.group(1))

            s_match = score_pattern.search(line)
            if s_match and current_time is not None:
                score = float(s_match.group(1))
                # Enforce minimum scene duration
                if not cut_points or (current_time - cut_points[-1]["time"]) >= min_scene_duration:
                    cut_points.append({"time": current_time, "score": score})
                current_time = None

        # Build contiguous scene intervals
        scenes: List[Dict[str, Any]] = []
        prev_time = 0.0
        scene_idx = 0

        for cut in cut_points:
            cut_time = cut["time"]
            if cut_time > prev_time:
                scenes.append({
                    "scene_index": scene_idx,
                    "start": round(prev_time, 3),
                    "end": round(cut_time, 3),
                    "duration": round(cut_time - prev_time, 3),
                    "score": round(cut["score"], 3),
                    "importance": "high" if cut["score"] > 0.45 else "medium"
                })
                scene_idx += 1
                prev_time = cut_time

        # Final scene extending to the end of the video
        if total_duration > prev_time or len(scenes) == 0:
            final_end = max(total_duration, prev_time + 1.0)
            scenes.append({
                "scene_index": scene_idx,
                "start": round(prev_time, 3),
                "end": round(final_end, 3),
                "duration": round(final_end - prev_time, 3),
                "score": 1.0 if scene_idx == 0 else 0.3,
                "importance": "high" if scene_idx == 0 else "medium"
            })

        logger.info(f"Scene detection completed: {len(scenes)} scenes identified in {video_path}")
        return scenes

    @staticmethod
    def extract_keyframes(
        video_path: str,
        scenes: List[Dict[str, Any]],
        output_dir: str
    ) -> List[str]:
        """
        Extracts representative image keyframes for each detected scene at its midpoint.
        """
        os.makedirs(output_dir, exist_ok=True)
        keyframe_paths: List[str] = []

        for s in scenes:
            midpoint = round((s["start"] + s["end"]) / 2.0, 3)
            out_name = f"scene_{s['scene_index']}_t{midpoint:.1f}.jpg"
            out_path = os.path.join(output_dir, out_name)

            cmd = [
                "ffmpeg", "-y",
                "-ss", str(midpoint),
                "-i", video_path,
                "-frames:v", "1",
                "-q:v", "3",
                out_path
            ]
            try:
                run_process(cmd, timeout=KEYFRAME_TIMEOUT)
                if os.path.exists(out_path):
                    keyframe_paths.append(out_path)
                    s["keyframe_path"] = out_path
            except Exception as e:
                logger.warning(f"Failed to extract keyframe at {midpoint}s: {e}")

        return keyframe_paths

    @staticmethod
    def generate_visual_descriptions(scenes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Generates contextual scene descriptions and semantic tags based on scene duration,
        ordering, and importance.
        """
        for s in scenes:
            idx = s.get("scene_index", 0)
            dur = s.get("duration", 0.0)

            if idx == 0:
                s["description"] = "Opening sequence / Hook shot"
                s["tags"] = ["intro", "hook", "opening"]
            elif dur > 6.0:
                s["description"] = f"Extended primary shot ({dur:.1f}s) - key subject focus"
                s["tags"] = ["dialogue", "focus", "monologue"]
            elif dur < 2.0:
                s["description"] = f"Quick b-roll cut or dynamic transition ({dur:.1f}s)"
                s["tags"] = ["b-roll", "fast-cut", "action"]
            else:
                s["description"] = f"Standard narrative progression ({dur:.1f}s)"
                s["tags"] = ["story", "progression"]

        return scenes

