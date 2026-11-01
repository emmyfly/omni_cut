import copy
import uuid
from typing import List, Dict, Any, Tuple
from packages.timeline_spec.src.timeline_schema import TimelineData, Track, Clip, CaptionCue


class TimelineOperations:
    @staticmethod
    def excise_silence_from_timeline(
        timeline: TimelineData,
        asset_id: str,
        silence_intervals: List[Dict[str, float]],
        min_silence_threshold: float = 0.6
    ) -> Tuple[TimelineData, Dict[str, Any]]:
        """
        Non-destructively cuts out silent segments from timeline clips that reference asset_id,
        seamlessly stitching the remaining speech segments and shifting subsequent clips.
        """
        # Filter silences meeting the threshold
        valid_silences = [
            s for s in silence_intervals 
            if (s["end"] - s["start"]) >= min_silence_threshold
        ]
        valid_silences.sort(key=lambda s: s["start"])

        if not valid_silences:
            return timeline, {"cuts_count": 0, "saved_seconds": 0.0}

        new_timeline = copy.deepcopy(timeline)
        total_time_saved = 0.0
        total_cuts_made = 0

        for track in new_timeline.tracks:
            if track.type not in ["video", "audio"]:
                continue

            new_clips: List[Clip] = []
            current_cursor = 0.0

            for clip in track.clips:
                if clip.asset_id != asset_id:
                    # Clip belongs to another asset; keep it but adjust its timeline position
                    clip_duration = clip.timeline_out - clip.timeline_in
                    clip.timeline_in = current_cursor
                    clip.timeline_out = round(current_cursor + clip_duration, 3)
                    current_cursor = clip.timeline_out
                    new_clips.append(clip)
                    continue

                # Find silences that overlap with this clip's source range
                clip_start = clip.source_in
                clip_end = clip.source_out

                overlapping_silences = []
                for s in valid_silences:
                    if s["end"] > clip_start and s["start"] < clip_end:
                        # Clip overlap bounds
                        clamped_start = max(clip_start, s["start"])
                        clamped_end = min(clip_end, s["end"])
                        if clamped_end > clamped_start:
                            overlapping_silences.append((clamped_start, clamped_end))

                if not overlapping_silences:
                    # No silences in this clip
                    clip_duration = clip.timeline_out - clip.timeline_in
                    clip.timeline_in = current_cursor
                    clip.timeline_out = round(current_cursor + clip_duration, 3)
                    current_cursor = clip.timeline_out
                    new_clips.append(clip)
                    continue

                # Compute speech/sound segments between silences
                speech_segments: List[Tuple[float, float]] = []
                last_pos = clip_start

                for s_start, s_end in overlapping_silences:
                    if s_start > last_pos:
                        speech_segments.append((last_pos, s_start))
                    silence_duration = s_end - s_start
                    total_time_saved += silence_duration
                    total_cuts_made += 1
                    last_pos = s_end

                if last_pos < clip_end:
                    speech_segments.append((last_pos, clip_end))

                # Create new sub-clips for each speech segment
                for seg_start, seg_end in speech_segments:
                    seg_duration = (seg_end - seg_start) / clip.speed
                    if seg_duration <= 0.05:
                        continue  # Skip micro-blips under 50ms

                    sub_clip = Clip(
                        id=f"clip_{uuid.uuid4().hex[:8]}",
                        asset_id=clip.asset_id,
                        timeline_in=round(current_cursor, 3),
                        timeline_out=round(current_cursor + seg_duration, 3),
                        source_in=round(seg_start, 3),
                        source_out=round(seg_end, 3),
                        speed=clip.speed,
                        volume=clip.volume,
                        name=f"{clip.name or 'Clip'} (Cut)",
                        transforms=clip.transforms
                    )
                    current_cursor = sub_clip.timeline_out
                    new_clips.append(sub_clip)

            track.clips = new_clips

        # Recalculate total duration
        max_duration = 0.0
        for track in new_timeline.tracks:
            for c in track.clips:
                if c.timeline_out > max_duration:
                    max_duration = c.timeline_out
            for cue in (track.cues or []):
                if cue.end > max_duration:
                    max_duration = cue.end

        new_timeline.duration_seconds = round(max_duration, 3)

        return new_timeline, {
            "cuts_count": total_cuts_made,
            "saved_seconds": round(total_time_saved, 3),
            "new_duration": new_timeline.duration_seconds
        }

