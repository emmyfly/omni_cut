import re
import uuid
import html
from typing import List, Tuple, Optional
from packages.timeline_spec.src.timeline_schema import CaptionCue, CaptionStyle


class SubtitleParseError(ValueError):
    """Raised when imported subtitle file content is malformed or invalid."""
    pass


# Sanitization pattern to strip executable or dangerous tags
UNSAFE_TAGS_PATTERN = re.compile(
    r"<\s*(?:script|iframe|object|embed|applet|meta|link|style)[^>]*>.*?<\s*/\s*(?:script|iframe|object|embed|applet|meta|link|style)\s*>|<\s*(?:script|iframe|object|embed|applet|meta|link|style)[^>]*>",
    re.IGNORECASE | re.DOTALL
)


class SubtitleParser:
    """
    Parses and validates SRT and WebVTT subtitle files into standardized CaptionCue models.
    Enforces UTF-8 encoding, chronological timestamps, speaker extraction, and security sanitization.
    """

    @staticmethod
    def _sanitize_text(text: str) -> str:
        """Strips HTML script/iframe tags and cleans text."""
        sanitized = UNSAFE_TAGS_PATTERN.sub("", text)
        return sanitized.strip()

    @staticmethod
    def _parse_timestamp(ts_str: str) -> float:
        """
        Parses SRT or WebVTT timestamp into seconds.
        SRT: HH:MM:SS,mmm
        VTT: HH:MM:SS.mmm or MM:SS.mmm
        """
        clean = ts_str.strip().replace(",", ".")
        parts = clean.split(":")
        try:
            if len(parts) == 3:
                hours = float(parts[0])
                minutes = float(parts[1])
                seconds = float(parts[2])
                return round(hours * 3600 + minutes * 60 + seconds, 3)
            elif len(parts) == 2:
                minutes = float(parts[0])
                seconds = float(parts[1])
                return round(minutes * 60 + seconds, 3)
            else:
                raise ValueError
        except Exception:
            raise SubtitleParseError(f"Invalid timestamp format: '{ts_str}'")

    @classmethod
    def _extract_speaker(cls, text: str) -> Tuple[str, Optional[str], Optional[str]]:
        """
        Extracts speaker labels formatted as [Speaker]: text, <v Speaker>text</v>, or Speaker: text.
        Returns (clean_text, speaker_id, speaker_name).
        """
        # 1. WebVTT voice tag: <v Speaker Name>Text</v>
        v_match = re.search(r"<\s*v\s+([^>]+)>(.*?)<\s*/\s*v\s*>", text, re.IGNORECASE | re.DOTALL)
        if v_match:
            spk_name = v_match.group(1).strip()
            clean_text = v_match.group(2).strip()
            spk_id = f"spk_{re.sub(r'[^a-zA-Z0-9_]', '_', spk_name.lower())}"
            return clean_text, spk_id, spk_name

        # 2. Bracketed label: [Speaker Name]: Text
        bracket_match = re.match(r"^\[([^\]]+)\]\s*:\s*(.*)$", text, re.DOTALL)
        if bracket_match:
            spk_name = bracket_match.group(1).strip()
            clean_text = bracket_match.group(2).strip()
            spk_id = f"spk_{re.sub(r'[^a-zA-Z0-9_]', '_', spk_name.lower())}"
            return clean_text, spk_id, spk_name

        # 3. Colon label: Speaker Name: Text (only if short identifier)
        colon_match = re.match(r"^([A-Z][a-zA-Z0-9_\s]{1,24})\s*:\s*(.*)$", text, re.DOTALL)
        if colon_match:
            spk_name = colon_match.group(1).strip()
            clean_text = colon_match.group(2).strip()
            spk_id = f"spk_{re.sub(r'[^a-zA-Z0-9_]', '_', spk_name.lower())}"
            return clean_text, spk_id, spk_name

        return text, None, None

    @classmethod
    def parse_srt(cls, content: str) -> List[CaptionCue]:
        """
        Parses SubRip (.srt) subtitle string into validated CaptionCue list.
        """
        if not content or not content.strip():
            return []

        # Normalize line endings
        text = content.replace("\r\n", "\n").replace("\r", "\n").strip()
        blocks = re.split(r"\n\s*\n", text)
        cues: List[CaptionCue] = []

        arrow_pattern = re.compile(r"([0-9:.,]+)\s*-->\s*([0-9:.,]+)")

        for b_idx, block in enumerate(blocks, start=1):
            lines = [l.strip() for l in block.split("\n") if l.strip()]
            if not lines:
                continue

            # Find the line with the timestamp arrow
            time_line_idx = -1
            time_match = None
            for idx, line in enumerate(lines[:3]):
                match = arrow_pattern.search(line)
                if match:
                    time_line_idx = idx
                    time_match = match
                    break

            if not time_match or time_line_idx == -1:
                raise SubtitleParseError(f"Block {b_idx} missing valid timestamp arrow (-->): '{lines[0]}'")

            start_sec = cls._parse_timestamp(time_match.group(1))
            end_sec = cls._parse_timestamp(time_match.group(2))

            if start_sec < 0.0:
                raise SubtitleParseError(f"Block {b_idx} contains negative start timestamp: {start_sec}s")
            if end_sec <= start_sec:
                raise SubtitleParseError(
                    f"Block {b_idx} end timestamp ({end_sec}s) must be greater than start timestamp ({start_sec}s)"
                )

            # Everything after the timestamp line is subtitle text
            text_lines = lines[time_line_idx + 1:]
            raw_text = " ".join(text_lines)
            sanitized = cls._sanitize_text(raw_text)
            if not sanitized:
                continue

            clean_text, spk_id, spk_name = cls._extract_speaker(sanitized)

            cues.append(CaptionCue(
                id=f"cue_srt_{uuid.uuid4().hex[:8]}",
                start=start_sec,
                end=end_sec,
                text=clean_text,
                speaker_id=spk_id,
                speaker_name=spk_name
            ))

        return cues

    @classmethod
    def parse_vtt(cls, content: str) -> List[CaptionCue]:
        """
        Parses WebVTT (.vtt) subtitle string into validated CaptionCue list.
        """
        if not content or not content.strip():
            return []

        text = content.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text.upper().startswith("WEBVTT"):
            raise SubtitleParseError("Missing WEBVTT header at the beginning of the file")

        # Strip header line
        header_end = text.find("\n\n")
        body = text[header_end + 2:] if header_end != -1 else ""
        blocks = re.split(r"\n\s*\n", body)
        cues: List[CaptionCue] = []

        arrow_pattern = re.compile(r"([0-9:.,]+)\s*-->\s*([0-9:.,]+)")

        for b_idx, block in enumerate(blocks, start=1):
            lines = [l.strip() for l in block.split("\n") if l.strip()]
            if not lines:
                continue

            time_line_idx = -1
            time_match = None
            for idx, line in enumerate(lines[:3]):
                match = arrow_pattern.search(line)
                if match:
                    time_line_idx = idx
                    time_match = match
                    break

            if not time_match or time_line_idx == -1:
                continue

            start_sec = cls._parse_timestamp(time_match.group(1))
            end_sec = cls._parse_timestamp(time_match.group(2))

            if start_sec < 0.0 or end_sec <= start_sec:
                raise SubtitleParseError(f"Block {b_idx} contains invalid timestamps: [{start_sec}s -> {end_sec}s]")

            text_lines = lines[time_line_idx + 1:]
            raw_text = " ".join(text_lines)
            sanitized = cls._sanitize_text(raw_text)
            if not sanitized:
                continue

            clean_text, spk_id, spk_name = cls._extract_speaker(sanitized)

            cues.append(CaptionCue(
                id=f"cue_vtt_{uuid.uuid4().hex[:8]}",
                start=start_sec,
                end=end_sec,
                text=clean_text,
                speaker_id=spk_id,
                speaker_name=spk_name
            ))

        return cues

