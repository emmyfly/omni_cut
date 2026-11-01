from typing import List, Dict, Any, Optional
from packages.timeline_spec.src.timeline_schema import CaptionCue, TimelineData, TrackType


class CaptionQualityChecker:
    """
    Quality control engine inspecting subtitle streams for:
    - Overlapping cues
    - Reading speed (Characters Per Second: CPS)
    - Line length (Characters Per Line: CPL)
    - Chronological timestamp violations
    - Duration bounds & safe-area margin compliance
    - Missing speaker labels in multi-speaker projects
    """

    MAX_LINE_LENGTH = 42         # Standard subtitle maximum characters per line
    MAX_RECOMMENDED_CPS = 21.0   # Characters per second (CPS > 21 is too fast for viewer comprehension)
    MIN_CUE_DURATION = 0.5       # Subtitles shorter than 0.5s are difficult to read
    SAFE_AREA_MIN_MARGIN = 0.05  # At least 5% safe-area padding from canvas edges

    @classmethod
    def inspect(
        cls,
        cues: List[CaptionCue],
        video_duration: Optional[float] = None,
        require_speakers: bool = False
    ) -> Dict[str, Any]:
        """
        Runs quality control validation on caption cues.
        Returns score (0-100), issue counts, and actionable warning list.
        """
        warnings: List[Dict[str, Any]] = []
        overlaps_count = 0
        speed_violations_count = 0
        length_violations_count = 0
        timestamp_violations_count = 0
        missing_speakers_count = 0
        bounds_violations_count = 0

        sorted_cues = sorted(cues, key=lambda c: c.start)

        for i, cue in enumerate(sorted_cues):
            cue_dur = cue.end - cue.start
            text_clean = cue.text.strip()
            char_count = len(text_clean)

            # 1. Timestamp validation
            if cue.start < 0.0 or cue.end <= cue.start:
                timestamp_violations_count += 1
                warnings.append({
                    "cue_id": cue.id,
                    "type": "INVALID_TIMESTAMPS",
                    "severity": "error",
                    "message": f"Cue '{cue.id}' has invalid timestamps: [{cue.start}s -> {cue.end}s]"
                })

            # 2. Duration bounds check
            if video_duration and cue.end > (video_duration + 0.1):
                bounds_violations_count += 1
                warnings.append({
                    "cue_id": cue.id,
                    "type": "EXCEEDS_VIDEO_DURATION",
                    "severity": "warning",
                    "message": f"Cue '{cue.id}' ends at {cue.end}s, which exceeds video duration ({video_duration:.1f}s)"
                })

            # 3. Minimum cue duration check
            if 0 < cue_dur < cls.MIN_CUE_DURATION:
                warnings.append({
                    "cue_id": cue.id,
                    "type": "TOO_SHORT",
                    "severity": "info",
                    "message": f"Cue '{cue.id}' duration ({cue_dur:.2f}s) is shorter than recommended 0.5s"
                })

            # 4. Reading speed check (CPS)
            if cue_dur > 0:
                cps = char_count / cue_dur
                if cps > cls.MAX_RECOMMENDED_CPS:
                    speed_violations_count += 1
                    warnings.append({
                        "cue_id": cue.id,
                        "type": "FAST_READING_SPEED",
                        "severity": "warning",
                        "message": f"Cue '{cue.id}' reading speed is {cps:.1f} CPS (recommended max {cls.MAX_RECOMMENDED_CPS} CPS)"
                    })

            # 5. Line length check (CPL)
            lines = text_clean.split("\n")
            for l_idx, line in enumerate(lines):
                if len(line.strip()) > cls.MAX_LINE_LENGTH:
                    length_violations_count += 1
                    warnings.append({
                        "cue_id": cue.id,
                        "type": "LINE_TOO_LONG",
                        "severity": "warning",
                        "message": f"Cue '{cue.id}' line {l_idx + 1} is {len(line)} chars (max recommended {cls.MAX_LINE_LENGTH})"
                    })

            # 6. Overlap with subsequent cue
            if i < len(sorted_cues) - 1:
                next_cue = sorted_cues[i + 1]
                if cue.end > next_cue.start + 0.05:  # 50ms tolerance
                    overlap_dur = round(cue.end - next_cue.start, 3)
                    overlaps_count += 1
                    warnings.append({
                        "cue_id": cue.id,
                        "type": "OVERLAPPING_CUES",
                        "severity": "error",
                        "message": f"Cue '{cue.id}' overlaps with '{next_cue.id}' by {overlap_dur}s"
                    })

            # 7. Missing speaker check
            if require_speakers and not (cue.speaker_id or cue.speaker_name):
                missing_speakers_count += 1
                warnings.append({
                    "cue_id": cue.id,
                    "type": "MISSING_SPEAKER",
                    "severity": "info",
                    "message": f"Cue '{cue.id}' does not have a speaker label assigned"
                })

            # 8. Safe area margin check
            if cue.style and cue.style.safe_area:
                margin = cue.style.safe_area_margin_y or 0.08
                if margin < cls.SAFE_AREA_MIN_MARGIN:
                    warnings.append({
                        "cue_id": cue.id,
                        "type": "UNSAFE_MARGIN",
                        "severity": "warning",
                        "message": f"Cue '{cue.id}' safe area margin ({margin}) is below recommended {cls.SAFE_AREA_MIN_MARGIN}"
                    })

        # Calculate Quality Score out of 100
        deductions = (
            timestamp_violations_count * 25 +
            overlaps_count * 15 +
            speed_violations_count * 5 +
            length_violations_count * 3 +
            bounds_violations_count * 10 +
            missing_speakers_count * 2
        )
        quality_score = max(0, min(100, 100 - deductions))

        return {
            "cues_count": len(cues),
            "quality_score": quality_score,
            "is_valid": timestamp_violations_count == 0 and overlaps_count == 0,
            "issues_summary": {
                "overlaps": overlaps_count,
                "invalid_timestamps": timestamp_violations_count,
                "speed_violations": speed_violations_count,
                "length_violations": length_violations_count,
                "bounds_violations": bounds_violations_count,
                "missing_speakers": missing_speakers_count
            },
            "warnings": warnings
        }

