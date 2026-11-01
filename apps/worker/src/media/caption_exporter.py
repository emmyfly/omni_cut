import math
from typing import List
from packages.timeline_spec.src.timeline_schema import CaptionCue


class CaptionExporter:
    """
    Exports timeline subtitle cues into industry-standard SRT and WebVTT formats.
    Supports speaker identification tags.
    """

    @staticmethod
    def _format_srt_timestamp(seconds: float) -> str:
        """Formats seconds into SRT timestamp: HH:MM:SS,mmm"""
        sec = max(0.0, seconds)
        hours = int(sec // 3600)
        minutes = int((sec % 3600) // 60)
        secs = int(sec % 60)
        millis = int(round((sec - math.floor(sec)) * 1000))
        if millis >= 1000:
            millis = 999
        return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"

    @staticmethod
    def _format_vtt_timestamp(seconds: float) -> str:
        """Formats seconds into WebVTT timestamp: HH:MM:SS.mmm"""
        sec = max(0.0, seconds)
        hours = int(sec // 3600)
        minutes = int((sec % 3600) // 60)
        secs = int(sec % 60)
        millis = int(round((sec - math.floor(sec)) * 1000))
        if millis >= 1000:
            millis = 999
        return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"

    @classmethod
    def to_srt(cls, cues: List[CaptionCue]) -> str:
        """
        Converts caption cues into SRT subtitle string.
        """
        if not cues:
            return ""

        sorted_cues = sorted(cues, key=lambda c: c.start)
        lines: List[str] = []

        for index, cue in enumerate(sorted_cues, start=1):
            start_str = cls._format_srt_timestamp(cue.start)
            end_str = cls._format_srt_timestamp(max(cue.end, cue.start + 0.1))
            
            # Format text with speaker tag if present
            speaker_tag = f"[{cue.speaker_name or cue.speaker_id}]: " if (cue.speaker_name or cue.speaker_id) else ""
            cue_text = f"{speaker_tag}{cue.text.strip()}"

            lines.append(f"{index}")
            lines.append(f"{start_str} --> {end_str}")
            lines.append(f"{cue_text}")
            lines.append("")

        return "\n".join(lines).strip() + "\n"

    @classmethod
    def to_vtt(cls, cues: List[CaptionCue]) -> str:
        """
        Converts caption cues into WebVTT subtitle string.
        """
        sorted_cues = sorted(cues, key=lambda c: c.start)
        lines: List[str] = ["WEBVTT", ""]

        for index, cue in enumerate(sorted_cues, start=1):
            start_str = cls._format_vtt_timestamp(cue.start)
            end_str = cls._format_vtt_timestamp(max(cue.end, cue.start + 0.1))

            if cue.speaker_name or cue.speaker_id:
                speaker_label = cue.speaker_name or cue.speaker_id
                cue_text = f"<v {speaker_label}>{cue.text.strip()}</v>"
            else:
                cue_text = cue.text.strip()

            lines.append(f"{index}")
            lines.append(f"{start_str} --> {end_str}")
            lines.append(f"{cue_text}")
            lines.append("")

        return "\n".join(lines).strip() + "\n"

