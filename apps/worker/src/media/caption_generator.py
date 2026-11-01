import os
import uuid
import logging
from typing import List, Dict, Any, Optional, Tuple
from packages.timeline_spec.src.timeline_schema import CaptionCue, CaptionStyle, Track, TrackType, TimelineData

logger = logging.getLogger(__name__)


class CaptionGenerator:
    @staticmethod
    def group_words_into_cues(
        words: List[Dict[str, Any]],
        max_words_per_cue: int = 5,
        max_pause_seconds: float = 0.4,
        style: Optional[CaptionStyle] = None
    ) -> List[CaptionCue]:
        """
        Groups word-level timestamps into natural, rhythmic subtitle cue cards.
        Words input format: [{"word": "Hello", "start": 0.2, "end": 0.5}, ...]
        """
        if not words:
            return []

        cues: List[CaptionCue] = []
        current_words: List[str] = []
        current_start: Optional[float] = None
        last_end: Optional[float] = None
        current_speaker_id: Optional[str] = None
        current_speaker_name: Optional[str] = None

        default_style = style or CaptionStyle(
            font_family="Inter",
            font_size=42,
            color="#FFFFFF",
            highlight_color="#FFD700",
            position="bottom",
            animation="pop"
        )

        for w in words:
            word_text = w.get("word", "").strip()
            w_start = float(w.get("start", 0.0))
            w_end = float(w.get("end", w_start + 0.3))
            w_speaker_id = w.get("speaker_id")
            w_speaker_name = w.get("speaker_name")

            if current_start is None:
                current_start = w_start
                current_speaker_id = w_speaker_id
                current_speaker_name = w_speaker_name

            # Check if we should flush the current group
            speaker_changed = current_speaker_id is not None and w_speaker_id != current_speaker_id
            pause_exceeded = last_end is not None and (w_start - last_end) > max_pause_seconds
            word_limit_reached = len(current_words) >= max_words_per_cue

            if (speaker_changed or pause_exceeded or word_limit_reached) and current_words:
                cues.append(CaptionCue(
                    id=f"cue_{uuid.uuid4().hex[:8]}",
                    start=round(current_start, 3),
                    end=round(last_end or w_start, 3),
                    text=" ".join(current_words),
                    style=default_style,
                    speaker_id=current_speaker_id,
                    speaker_name=current_speaker_name
                ))
                current_words = []
                current_start = w_start
                current_speaker_id = w_speaker_id
                current_speaker_name = w_speaker_name

            current_words.append(word_text)
            last_end = w_end

        if current_words and current_start is not None and last_end is not None:
            cues.append(CaptionCue(
                id=f"cue_{uuid.uuid4().hex[:8]}",
                start=round(current_start, 3),
                end=round(last_end, 3),
                text=" ".join(current_words),
                style=default_style,
                speaker_id=current_speaker_id,
                speaker_name=current_speaker_name
            ))

        return cues

    @staticmethod
    def attach_cues_to_timeline(timeline: TimelineData, cues: List[CaptionCue]) -> TimelineData:
        """Adds or updates the caption track in the timeline with generated subtitle cues."""
        caption_track = next((t for t in timeline.tracks if t.type == TrackType.CAPTION), None)
        if not caption_track:
            caption_track = Track(
                id=f"trk_caption_{uuid.uuid4().hex[:6]}",
                name="Animated Captions",
                type=TrackType.CAPTION,
                order=len(timeline.tracks),
                clips=[],
                cues=[]
            )
            timeline.tracks.append(caption_track)

        caption_track.cues = cues
        return timeline

    @staticmethod
    def update_cue(
        timeline: TimelineData,
        cue_id: str,
        text: Optional[str] = None,
        start: Optional[float] = None,
        end: Optional[float] = None,
        speaker_name: Optional[str] = None
    ) -> bool:
        """
        Updates an existing caption cue's text, timestamps, or speaker identification.
        Supports human-in-the-loop transcription corrections.
        """
        caption_track = next((t for t in timeline.tracks if t.type == TrackType.CAPTION), None)
        if not caption_track or not caption_track.cues:
            return False
        for cue in caption_track.cues:
            if cue.id == cue_id:
                if text is not None:
                    cue.text = text.strip()
                if start is not None:
                    cue.start = round(max(0.0, float(start)), 3)
                if end is not None:
                    cue.end = round(max(cue.start + 0.1, float(end)), 3)
                if speaker_name is not None:
                    cue.speaker_name = speaker_name.strip()
                return True
        return False

    @staticmethod
    def add_cue(
        timeline: TimelineData,
        start: float,
        end: float,
        text: str,
        speaker_id: Optional[str] = None,
        speaker_name: Optional[str] = None,
        style: Optional[CaptionStyle] = None,
        track_id: Optional[str] = None
    ) -> CaptionCue:
        """Adds a new caption cue to the timeline and keeps cues chronologically sorted."""
        caption_track = None
        if track_id:
            caption_track = next((t for t in timeline.tracks if t.id == track_id), None)
        if not caption_track:
            caption_track = next((t for t in timeline.tracks if t.type == TrackType.CAPTION), None)

        if not caption_track:
            caption_track = Track(
                id=f"trk_caption_{uuid.uuid4().hex[:6]}",
                name="Animated Captions",
                type=TrackType.CAPTION,
                order=len(timeline.tracks),
                clips=[],
                cues=[]
            )
            timeline.tracks.append(caption_track)

        if caption_track.cues is None:
            caption_track.cues = []

        new_cue = CaptionCue(
            id=f"cue_{uuid.uuid4().hex[:8]}",
            start=round(max(0.0, float(start)), 3),
            end=round(max(float(start) + 0.1, float(end)), 3),
            text=text.strip(),
            speaker_id=speaker_id,
            speaker_name=speaker_name,
            style=style or CaptionStyle()
        )
        caption_track.cues.append(new_cue)
        caption_track.cues.sort(key=lambda c: c.start)
        return new_cue

    @staticmethod
    def delete_cue(timeline: TimelineData, cue_id: str) -> bool:
        """Deletes a caption cue from any caption track in the timeline."""
        for track in timeline.tracks:
            if track.type == TrackType.CAPTION and track.cues:
                for idx, cue in enumerate(track.cues):
                    if cue.id == cue_id:
                        track.cues.pop(idx)
                        return True
        return False

    @staticmethod
    def split_cue(timeline: TimelineData, cue_id: str, split_time: float) -> Optional[Tuple[CaptionCue, CaptionCue]]:
        """
        Splits a caption segment into two contiguous sub-cues at split_time.
        Words are partitioned proportionally across the two halves.
        """
        for track in timeline.tracks:
            if track.type == TrackType.CAPTION and track.cues:
                for idx, cue in enumerate(track.cues):
                    if cue.id == cue_id:
                        if not (cue.start < split_time < cue.end):
                            raise ValueError(
                                f"split_time ({split_time}s) must fall strictly between cue start ({cue.start}s) and end ({cue.end}s)"
                            )

                        words = cue.text.split()
                        cue_dur = cue.end - cue.start
                        split_ratio = (split_time - cue.start) / cue_dur
                        split_idx = max(1, min(len(words) - 1, int(round(len(words) * split_ratio))))

                        text_1 = " ".join(words[:split_idx]) or words[0]
                        text_2 = " ".join(words[split_idx:]) or (words[-1] if len(words) > 1 else "")

                        cue_1 = CaptionCue(
                            id=cue.id,
                            start=cue.start,
                            end=round(split_time, 3),
                            text=text_1,
                            speaker_id=cue.speaker_id,
                            speaker_name=cue.speaker_name,
                            style=cue.style
                        )
                        cue_2 = CaptionCue(
                            id=f"cue_{uuid.uuid4().hex[:8]}",
                            start=round(split_time, 3),
                            end=cue.end,
                            text=text_2,
                            speaker_id=cue.speaker_id,
                            speaker_name=cue.speaker_name,
                            style=cue.style
                        )

                        track.cues[idx] = cue_1
                        track.cues.insert(idx + 1, cue_2)
                        return cue_1, cue_2
        return None

    @staticmethod
    def merge_cues(timeline: TimelineData, cue_id_1: str, cue_id_2: str) -> Optional[CaptionCue]:
        """
        Merges two adjacent caption cues into a single contiguous cue.
        """
        for track in timeline.tracks:
            if track.type == TrackType.CAPTION and track.cues:
                c1_idx = next((i for i, c in enumerate(track.cues) if c.id == cue_id_1), None)
                c2_idx = next((i for i, c in enumerate(track.cues) if c.id == cue_id_2), None)

                if c1_idx is not None and c2_idx is not None:
                    first_idx, second_idx = sorted([c1_idx, c2_idx])
                    cue_a = track.cues[first_idx]
                    cue_b = track.cues[second_idx]

                    merged_text = f"{cue_a.text.strip()} {cue_b.text.strip()}".strip()
                    merged_cue = CaptionCue(
                        id=cue_a.id,
                        start=cue_a.start,
                        end=cue_b.end,
                        text=merged_text,
                        speaker_id=cue_a.speaker_id or cue_b.speaker_id,
                        speaker_name=cue_a.speaker_name or cue_b.speaker_name,
                        style=cue_a.style or cue_b.style
                    )

                    # Replace first, delete second
                    track.cues[first_idx] = merged_cue
                    track.cues.pop(second_idx)
                    return merged_cue
        return None

    @staticmethod
    def update_speaker(timeline: TimelineData, speaker_id: str, new_name: str) -> int:
        """
        Updates speaker label across all cues associated with speaker_id.
        """
        updated_count = 0
        for track in timeline.tracks:
            if track.type == TrackType.CAPTION and track.cues:
                for cue in track.cues:
                    if cue.speaker_id == speaker_id:
                        cue.speaker_name = new_name.strip()
                        updated_count += 1
        return updated_count

    @staticmethod
    def shift_captions(timeline: TimelineData, offset_seconds: float, after_time: float = 0.0) -> int:
        """
        Maintains synchronization during video trimming by shifting all captions
        starting at or after after_time by offset_seconds.
        """
        shifted_count = 0
        for track in timeline.tracks:
            if track.type == TrackType.CAPTION and track.cues:
                for cue in track.cues:
                    if cue.start >= after_time:
                        cue.start = round(max(0.0, cue.start + offset_seconds), 3)
                        cue.end = round(max(cue.start + 0.1, cue.end + offset_seconds), 3)
                        shifted_count += 1
        return shifted_count

