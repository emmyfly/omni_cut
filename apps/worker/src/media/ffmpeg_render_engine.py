import os
import re
import logging
import tempfile
import time
from typing import Dict, Any, List, Optional, Callable, Tuple
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, TrackType, Clip, Track, Transition, TransitionType, CaptionStyle
)
from apps.worker.src.media.ffmpeg_builder import FFmpegError, FFmpegEngine
from apps.worker.src.media.errors import FFmpegTimeout, ProcessCancelled
from apps.worker.src.media.process_runner import stream_process
from apps.worker.src.media.caption_exporter import CaptionExporter
from apps.worker.src.media import light_export
from apps.worker.src.media.size_budget import plan_size_budget, SizeBudgetError, MIN_VIDEO_KBPS

logger = logging.getLogger(__name__)


class RenderingCancelledException(Exception):
    """Raised when an in-progress rendering task is cancelled by user request."""
    pass


class RenderingValidationException(FFmpegError):
    """Raised when timeline data or transition parameters are invalid."""
    pass


def hex_to_ass_color(hex_str: Optional[str], default: str = "&H00FFFFFF") -> str:
    """Converts #RRGGBB or #RRGGBBAA to ASS/SSA &HAABBGGRR color format."""
    if not hex_str or not hex_str.startswith("#"):
        return default
    clean = hex_str.lstrip("#")
    if len(clean) == 6:
        r, g, b = clean[0:2], clean[2:4], clean[4:6]
        return f"&H00{b}{g}{r}".upper()
    elif len(clean) == 8:
        r, g, b, a = clean[0:2], clean[2:4], clean[4:6], clean[6:8]
        return f"&H{a}{b}{g}{r}".upper()
    return default


def build_ass_force_style(style: CaptionStyle, canvas_height: Optional[int] = 1080) -> str:
    """Translates high-level CaptionStyle into FFmpeg libass force_style directives."""
    h = canvas_height or 1080
    # Sanitize font family to prevent ASS/filtergraph injection
    raw_font = style.font_family or "Inter"
    font_name = re.sub(r"[^a-zA-Z0-9 _-]", "", raw_font).strip() or "Inter"
    font_size = max(14, int(style.font_size or 42) // 2)
    prim_col = hex_to_ass_color(style.color, "&H00FFFFFF")
    outline_col = hex_to_ass_color(style.outline_color, "&H00000000")
    back_col = hex_to_ass_color(style.background_color, "&H80000000")

    align = 2
    if style.position == "top":
        align = 6 if style.alignment == "center" else (5 if style.alignment == "left" else 7)
    elif style.position == "center":
        align = 10 if style.alignment == "center" else (9 if style.alignment == "left" else 11)
    else:
        align = 2 if style.alignment == "center" else (1 if style.alignment == "left" else 3)

    margin_v = int((style.safe_area_margin_y or 0.08) * h) if style.safe_area else 30
    border_style = 3 if style.background_color and "rgba(0, 0, 0, 0)" not in style.background_color else 1
    outline_w = int(style.outline_width or 2)

    return (
        f"FontName={font_name},"
        f"FontSize={font_size},"
        f"PrimaryColour={prim_col},"
        f"OutlineColour={outline_col},"
        f"BackColour={back_col},"
        f"BorderStyle={border_style},"
        f"Outline={outline_w},"
        f"Alignment={align},"
        f"MarginV={margin_v}"
    )


def generate_srt_content(timeline: TimelineData, selected_track_id: Optional[str] = None) -> Tuple[Optional[str], CaptionStyle]:
    """Retrieves selected or default subtitle track and serializes to SRT with style."""
    tracks = [t for t in timeline.tracks if t.type == TrackType.CAPTION and t.cues]
    if not tracks:
        return None, CaptionStyle()

    if selected_track_id:
        target = next((t for t in tracks if t.id == selected_track_id), tracks[0])
    else:
        target = next((t for t in tracks if t.is_original), tracks[0])

    style = target.cues[0].style if target.cues and target.cues[0].style else CaptionStyle()
    srt_str = CaptionExporter.to_srt(target.cues)
    return srt_str, style


class FFmpegRenderEngine:
    """
    Dedicated video rendering and transition engine for multi-track editing projects.
    Translates canonical TimelineData specifications into deterministic FFmpeg execution plans.
    """

    @classmethod
    def validate_project(cls, timeline: TimelineData, asset_file_map: Dict[str, str]) -> None:
        """
        Validates timeline integrity, ensuring referenced media exists and timestamps are valid.
        """
        if not timeline.tracks:
            raise RenderingValidationException("Cannot render timeline: No tracks found in project.")

        # Ensure at least one video or audio clip exists
        has_clips = any(
            t.clips for t in timeline.tracks if t.type in [TrackType.VIDEO, TrackType.AUDIO]
        )
        if not has_clips:
            raise RenderingValidationException("Cannot render timeline: No video or audio clips found in project.")

        # Verify referenced assets exist on disk
        for track in timeline.tracks:
            for clip in track.clips:
                if clip.asset_id not in asset_file_map:
                    raise RenderingValidationException(f"Asset '{clip.asset_id}' for clip '{clip.id}' missing from file map.")
                file_path = asset_file_map[clip.asset_id]
                if not os.path.exists(file_path):
                    raise RenderingValidationException(f"Media file not found on disk: {file_path}")

    @classmethod
    def render_timeline(
        cls,
        timeline: TimelineData,
        asset_file_map: Dict[str, str],
        output_file_path: str,
        target_preset: str = "fast",
        target_crf: int = 22,
        target_audio_bitrate: str = "192k",
        target_fps: Optional[float] = None,
        target_width: Optional[int] = None,
        target_height: Optional[int] = None,
        enable_denoise: bool = False,
        selected_caption_track_id: Optional[str] = None,
        target_size_bytes: Optional[int] = None,
        low_resource: bool = False,
        progress_callback: Optional[Callable[[int, str], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None
    ) -> Dict[str, Any]:
        """
        Renders a full multi-track project with transitions and audio mixing into an MP4 video.
        """
        cls.validate_project(timeline, asset_file_map)
        os.makedirs(os.path.dirname(output_file_path), exist_ok=True)

        if is_cancelled and is_cancelled():
            raise RenderingCancelledException("Rendering was cancelled before execution began.")

        canvas_width = target_width or timeline.canvas.width
        canvas_height = target_height or timeline.canvas.height
        fps = target_fps or timeline.canvas.fps or 30.0
        total_duration = max(0.1, timeline.duration_seconds)

        if progress_callback:
            progress_callback(5, "Compiling multi-track filtergraph")

        # Separate video and audio tracks
        active_video_tracks = [
            t for t in sorted(timeline.tracks, key=lambda tr: tr.order)
            if t.type == TrackType.VIDEO and not t.muted and t.clips
        ]
        active_audio_tracks = [
            t for t in sorted(timeline.tracks, key=lambda tr: tr.order)
            if t.type == TrackType.AUDIO and not t.muted and t.clips
        ]

        # Gather all unique referenced assets
        unique_asset_ids: List[str] = []
        for t in timeline.tracks:
            for c in t.clips:
                if c.asset_id not in unique_asset_ids:
                    unique_asset_ids.append(c.asset_id)

        input_args: List[str] = []
        for asset_id in unique_asset_ids:
            if low_resource:
                input_args.extend(light_export.decoder_args())
            input_args.extend(["-i", asset_file_map[asset_id]])

        asset_to_input_idx = {aid: idx for idx, aid in enumerate(unique_asset_ids)}

        filter_complex_parts: List[str] = []
        video_track_outputs: List[str] = []
        audio_stream_labels: List[str] = []

        # -------------------------------------------------------------
        # 1. PROCESS VIDEO TRACKS & TRANSITIONS
        # -------------------------------------------------------------
        for t_idx, track in enumerate(active_video_tracks):
            track_clips = sorted(track.clips, key=lambda c: c.timeline_in)
            if not track_clips:
                continue

            track_transitions = track.transitions or []
            active_trans = next((t for t in track_transitions if t.type != TransitionType.NONE), None)
            trans_dur = min(active_trans.duration_seconds, 2.0) if active_trans else 0.0

            processed_clip_labels: List[str] = []
            for c_idx, clip in enumerate(track_clips):
                in_idx = asset_to_input_idx[clip.asset_id]
                clip_label = f"v_t{t_idx}_c{c_idx}"
                v_scaled = f"{clip_label}_sc"

                clip_dur = max(0.1, (clip.source_out - clip.source_in) / (clip.speed or 1.0))

                # Video trim, speed, scale, and aspect ratio padding
                pts_expr = "PTS-STARTPTS"
                if clip.speed and clip.speed != 1.0:
                    pts_expr = f"(PTS-STARTPTS)/{clip.speed:.4f}"

                v_filter = (
                    f"[{in_idx}:v]trim=start={clip.source_in}:end={clip.source_out},"
                    f"setpts={pts_expr},"
                    f"scale={canvas_width}:{canvas_height}:force_original_aspect_ratio=decrease,"
                    f"pad={canvas_width}:{canvas_height}:(ow-iw)/2:(oh-ih)/2:black,"
                    f"setsar=1[{v_scaled}]"
                )
                filter_complex_parts.append(v_filter)

                # Check clip-level transitions (Fade In / Fade Out)
                current_v = v_scaled
                if clip.transition_in and clip.transition_in.type in [TransitionType.FADE_IN, TransitionType.CROSSFADE]:
                    d = min(clip.transition_in.duration_seconds, clip_dur / 2)
                    fade_in_label = f"{clip_label}_fi"
                    filter_complex_parts.append(f"[{current_v}]fade=t=in:st=0:d={d:.2f}[{fade_in_label}]")
                    current_v = fade_in_label

                if clip.transition_out and clip.transition_out.type in [TransitionType.FADE_OUT, TransitionType.DIP_TO_BLACK, TransitionType.FADE_TO_BLACK]:
                    d = min(clip.transition_out.duration_seconds, clip_dur / 2)
                    fade_out_label = f"{clip_label}_fo"
                    filter_complex_parts.append(f"[{current_v}]fade=t=out:st={max(0, clip_dur - d):.2f}:d={d:.2f}[{fade_out_label}]")
                    current_v = fade_out_label

                processed_clip_labels.append(current_v)

                # Collect audio from this video clip if not muted
                vol = clip.volume if clip.volume is not None else 1.0
                if vol > 0.0 and not track.muted:
                    a_label = f"a_t{t_idx}_c{c_idx}"
                    a_pts = "PTS-STARTPTS"
                    a_filter_chain = [
                        f"atrim=start={clip.source_in}:end={clip.source_out}",
                        f"asetpts={a_pts}"
                    ]
                    if clip.speed and clip.speed != 1.0:
                        a_filter_chain.append(f"atempo={clip.speed:.3f}")
                    if vol != 1.0:
                        a_filter_chain.append(f"volume={vol:.2f}")

                    # Audio fade in/out
                    if clip.transition_in and clip.transition_in.type in [TransitionType.FADE_IN, TransitionType.CROSSFADE]:
                        d = min(clip.transition_in.duration_seconds, clip_dur / 2)
                        a_filter_chain.append(f"afade=t=in:st=0:d={d:.2f}")
                    if clip.transition_out and clip.transition_out.type in [TransitionType.FADE_OUT, TransitionType.DIP_TO_BLACK, TransitionType.FADE_TO_BLACK]:
                        d = min(clip.transition_out.duration_seconds, clip_dur / 2)
                        a_filter_chain.append(f"afade=t=out:st={max(0, clip_dur - d):.2f}:d={d:.2f}")

                    # If track transition exists, apply smooth edge crossfades to prevent audio clicks
                    if active_trans:
                        if c_idx > 0:
                            a_filter_chain.append(f"afade=t=in:st=0:d={trans_dur:.2f}")
                        if c_idx < len(track_clips) - 1:
                            a_filter_chain.append(f"afade=t=out:st={max(0, clip_dur - trans_dur):.2f}:d={trans_dur:.2f}")

                    # Align audio on timeline (adjusted by transition overlap if active)
                    effective_in = max(0.0, clip.timeline_in - (c_idx * trans_dur if active_trans else 0.0))
                    delay_ms = int(effective_in * 1000)
                    if delay_ms > 0:
                        a_filter_chain.append(f"adelay={delay_ms}|{delay_ms}")

                    filter_complex_parts.append(f"[{in_idx}:a]{','.join(a_filter_chain)}[{a_label}]")
                    audio_stream_labels.append(a_label)

            # Combine clips on this video track with track-level transitions
            if len(processed_clip_labels) == 1:
                track_v_out = processed_clip_labels[0]
            else:
                if active_trans and active_trans.type in [TransitionType.CROSSFADE, TransitionType.DIP_TO_BLACK]:
                    # Multi-clip transition chain using xfade
                    prev_label = processed_clip_labels[0]
                    trans_mode = "fadeblack" if active_trans.type == TransitionType.DIP_TO_BLACK else "fade"
                    running_offset = max(0.1, (track_clips[0].source_out - track_clips[0].source_in) - trans_dur)

                    for k in range(1, len(processed_clip_labels)):
                        curr_label = processed_clip_labels[k]
                        xfade_out = f"v_t{t_idx}_xfade_{k}"
                        filter_complex_parts.append(
                            f"[{prev_label}][{curr_label}]xfade=transition={trans_mode}:duration={trans_dur:.2f}:offset={running_offset:.2f}[{xfade_out}]"
                        )
                        prev_label = xfade_out
                        k_dur = (track_clips[k].source_out - track_clips[k].source_in)
                        running_offset += max(0.1, k_dur - trans_dur)
                    track_v_out = prev_label
                else:
                    # Standard CUT concatenation
                    concat_ins = "".join(f"[{lbl}]" for lbl in processed_clip_labels)
                    track_concat_out = f"v_t{t_idx}_concat"
                    filter_complex_parts.append(f"{concat_ins}concat=n={len(processed_clip_labels)}:v=1:a=0[{track_concat_out}]")
                    track_v_out = track_concat_out

            video_track_outputs.append((track, track_v_out))

        # -------------------------------------------------------------
        # 2. PROCESS DEDICATED AUDIO TRACKS
        # -------------------------------------------------------------
        for at_idx, audio_track in enumerate(active_audio_tracks):
            for ac_idx, clip in enumerate(audio_track.clips):
                in_idx = asset_to_input_idx[clip.asset_id]
                a_label = f"a_track_{at_idx}_c{ac_idx}"
                vol = clip.volume if clip.volume is not None else 1.0

                a_chain = [
                    f"atrim=start={clip.source_in}:end={clip.source_out}",
                    "asetpts=PTS-STARTPTS"
                ]
                if clip.speed and clip.speed != 1.0:
                    a_chain.append(f"atempo={clip.speed:.3f}")
                if vol != 1.0:
                    a_chain.append(f"volume={vol:.2f}")

                delay_ms = int(clip.timeline_in * 1000)
                if delay_ms > 0:
                    a_chain.append(f"adelay={delay_ms}|{delay_ms}")

                filter_complex_parts.append(f"[{in_idx}:a]{','.join(a_chain)}[{a_label}]")
                audio_stream_labels.append(a_label)

        # -------------------------------------------------------------
        # 3. COMPOSITE MULTI-TRACK VIDEO LAYERS
        # -------------------------------------------------------------
        if not video_track_outputs:
            # Synthetic black screen if no video tracks
            filter_complex_parts.append(f"color=c=black:s={canvas_width}x{canvas_height}:d={total_duration}[v_master]")
            final_video_label = "v_master"
        elif len(video_track_outputs) == 1:
            final_video_label = video_track_outputs[0][1]
        else:
            # Base track (order 0) overlaid by subsequent tracks
            current_base = video_track_outputs[0][1]
            for lyr_idx, (track, overlay_lbl) in enumerate(video_track_outputs[1:], start=1):
                composite_out = f"v_comp_{lyr_idx}"
                filter_complex_parts.append(
                    f"[{current_base}][{overlay_lbl}]overlay=x=(W-w)/2:y=(H-h)/2:eof_action=pass[{composite_out}]"
                )
                current_base = composite_out
            final_video_label = current_base

        # -------------------------------------------------------------
        # 4. SUBTITLES / CAPTION OVERLAY (BURNED-IN)
        # -------------------------------------------------------------
        srt_content, caption_style = generate_srt_content(timeline, selected_caption_track_id)
        srt_file_path = None
        if srt_content:
            srt_file_path = output_file_path + ".srt"
            with open(srt_file_path, "w", encoding="utf-8") as f:
                f.write(srt_content)
            escaped_srt = srt_file_path.replace(":", "\\:").replace("\\", "/")
            ass_style_str = build_ass_force_style(caption_style, canvas_height=canvas_height)
            sub_filter = (
                f"[{final_video_label}]subtitles='{escaped_srt}':"
                f"force_style='{ass_style_str}'[v_subbed]"
            )
            filter_complex_parts.append(sub_filter)
            final_video_label = "v_subbed"

        # -------------------------------------------------------------
        # 5. AUDIO MIXING & MASTERING
        # -------------------------------------------------------------
        if not audio_stream_labels:
            # Fallback silent audio generator
            filter_complex_parts.append(f"anullsrc=r=44100:cl=stereo,atrim=end={total_duration}[a_master]")
            final_audio_label = "a_master"
        elif len(audio_stream_labels) == 1:
            if enable_denoise:
                filter_complex_parts.append(f"[{audio_stream_labels[0]}]highpass=f=80,afftdn=nr=10:nf=-50,loudnorm=I=-16:TP=-1.5:LRA=11[a_master]")
            else:
                filter_complex_parts.append(f"[{audio_stream_labels[0]}]loudnorm=I=-16:TP=-1.5:LRA=11[a_master]")
            final_audio_label = "a_master"
        else:
            inputs_str = "".join(f"[{lbl}]" for lbl in audio_stream_labels)
            mix_filter = f"{inputs_str}amix=inputs={len(audio_stream_labels)}:duration=longest:dropout_transition=2:normalize=0[a_mixed]"
            filter_complex_parts.append(mix_filter)
            if enable_denoise:
                filter_complex_parts.append("[a_mixed]highpass=f=80,afftdn=nr=10:nf=-50,loudnorm=I=-16:TP=-1.5:LRA=11[a_master]")
            else:
                filter_complex_parts.append("[a_mixed]loudnorm=I=-16:TP=-1.5:LRA=11[a_master]")
            final_audio_label = "a_master"

        filter_graph_str = ";\n".join(filter_complex_parts)

        # Build FFmpeg command. Everything up to the encoder settings is shared by every pass.
        if low_resource:
            # See media/light_export.py: keeps FFmpeg within a small server's memory and CPU
            target_preset = light_export.light_preset(target_preset)
            encoder_threads = ["-threads", str(light_export.ENCODER_THREADS),
                               "-x264-params", f"rc-lookahead={light_export.LOOKAHEAD_FRAMES}"]
            global_args = ["-filter_complex_threads", "1"]
        else:
            encoder_threads = ["-threads", str(min(4, os.cpu_count() or 4))]
            global_args = []
        base_cmd = [
            "ffmpeg", "-y", *global_args,
            *input_args,
            "-filter_complex", filter_graph_str,
            "-map", f"[{final_video_label}]",
            "-map", f"[{final_audio_label}]",
            "-t", f"{total_duration:.3f}",
            "-c:v", "libx264",
            "-preset", target_preset,
            *encoder_threads,
            "-r", str(fps),
            "-c:a", "aac",
        ]

        # Hard bound based on duration. stream_process enforces it, and checks for cancellation, even if
        # FFmpeg stops printing (a stalled encode used to block here forever).
        max_render_timeout = max(180.0, total_duration * 10.0)
        time_regex = re.compile(r"time=(\d+):(\d+):(\d+\.\d+)")

        def run_encode(cmd: List[str], lo: int, hi: int, label: str) -> None:
            """Run one FFmpeg pass, mapping its progress onto [lo, hi] percent."""
            logger.info(f"Executing render pass ({label}): {' '.join(cmd)}")
            last = lo

            def on_line(line: str) -> None:
                nonlocal last
                match = time_regex.search(line)
                if match and total_duration > 0:
                    hours, mins, secs = match.groups()
                    current_sec = int(hours) * 3600 + int(mins) * 60 + float(secs)
                    pct = min(hi, lo + int((current_sec / total_duration) * (hi - lo)))
                    if pct > last:
                        last = pct
                        if progress_callback:
                            progress_callback(pct, f"{label} ({pct}%)")

            try:
                returncode, tail = stream_process(
                    cmd,
                    timeout=max_render_timeout,
                    on_line=on_line,
                    should_cancel=is_cancelled,
                )
            except ProcessCancelled:
                raise RenderingCancelledException("Rendering job cancelled during encoding.")
            except FFmpegTimeout:
                raise FFmpegTimeout(f"Rendering process timed out after {max_render_timeout:.1f} seconds")
            if returncode != 0:
                full_err = "".join(tail[-20:])
                logger.error(f"FFmpeg failed with exit code {returncode}:\n{full_err}")
                raise FFmpegError(f"FFmpeg process exited with non-zero code {returncode}: {full_err}")

        if progress_callback:
            progress_callback(15, "Starting video encoding")

        try:
            if not target_size_bytes:
                # Default export: constant quality, size is whatever the content needs (unchanged behaviour).
                run_encode(base_cmd + ["-crf", str(target_crf), "-b:a", target_audio_bitrate,
                                       "-movflags", "+faststart", output_file_path], 15, 95, "Encoding video")
            else:
                cls._encode_to_size(run_encode, base_cmd, output_file_path, int(target_size_bytes),
                                    total_duration, target_audio_bitrate)
        finally:
            if srt_file_path and os.path.exists(srt_file_path):
                try:
                    os.remove(srt_file_path)
                except OSError:
                    pass

        if is_cancelled and is_cancelled():
            if os.path.exists(output_file_path):
                os.remove(output_file_path)
            raise RenderingCancelledException("Rendering cancelled.")

        if progress_callback:
            progress_callback(100, "Rendering complete")

        return FFmpegEngine.inspect(output_file_path)

    # Attempts after the first 2-pass encode if the file still comes out too big.
    SIZE_RETRIES = 2

    @staticmethod
    def _encode_to_size(run_encode, base_cmd: List[str], output_file_path: str, target_bytes: int,
                        duration: float, requested_audio: str) -> None:
        """x264 2-pass at a bitrate planned from the size; re-encode smaller if it overshoots.

        Never returns with a file bigger than target_bytes: it raises SizeBudgetError (and removes the
        file) instead, so the user is told rather than handed an export that breaks their limit.
        """
        audio_kbps = int(re.sub(r"[^0-9]", "", requested_audio) or 128)
        plan = plan_size_budget(target_bytes, duration, audio_kbps)   # raises if impossible
        video_kbps = plan.video_kbps
        out_dir = os.path.dirname(output_file_path) or "."
        with tempfile.TemporaryDirectory(dir=out_dir, prefix=".twopass_") as pass_dir:
            log = os.path.join(pass_dir, "x264")
            audio_args = ["-b:a", f"{plan.audio_kbps}k"]
            for attempt in range(1 + FFmpegRenderEngine.SIZE_RETRIES):
                rate = ["-b:v", f"{video_kbps}k", "-passlogfile", log]
                run_encode(base_cmd + rate + ["-pass", "1", *audio_args, "-f", "null", os.devnull],
                           15, 50, "Analysing video for the size limit")
                run_encode(base_cmd + rate + ["-pass", "2", *audio_args, "-movflags", "+faststart",
                                              output_file_path], 50, 95, "Encoding video to fit the size")
                size = os.path.getsize(output_file_path)
                if size <= target_bytes:
                    logger.info(f"Sized export: {size} bytes <= {target_bytes} at {video_kbps} kbps "
                                f"(attempt {attempt + 1})")
                    return
                logger.warning(f"Sized export overshot: {size} > {target_bytes} bytes at {video_kbps} kbps; "
                               "retrying smaller")
                # Only the video part shrinks when the video bitrate drops; audio and container stay. Scale by
                # the video bytes this attempt really produced, which also absorbs x264's own overshoot.
                audio_bytes = plan.audio_kbps * 1000 / 8 * duration
                video_kbps = int(video_kbps * max(target_bytes * 0.98 - audio_bytes, 0) / max(size - audio_bytes, 1))
                if video_kbps < MIN_VIDEO_KBPS:
                    break
        if os.path.exists(output_file_path):
            os.remove(output_file_path)
        raise SizeBudgetError(
            f"Could not fit the export into {target_bytes / 1_000_000:.2f} MB. Try a larger size."
        )
