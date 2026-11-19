import os
import tempfile
import subprocess
import pytest
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, Clip, TrackType, CaptionCue, CaptionStyle, CanvasConfig
)
from apps.worker.src.media.subtitle_parser import SubtitleParser, SubtitleParseError
from apps.worker.src.media.caption_exporter import CaptionExporter
from apps.worker.src.media.caption_generator import CaptionGenerator
from apps.worker.src.media.caption_qc import CaptionQualityChecker
from apps.worker.src.media.translation_service import TranslationService
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine


@pytest.fixture(autouse=True)
def _placeholder_ai_enabled():
    """These tests exercise the placeholder transcription/translation paths, which are off by default."""
    from apps.api.src.core.config import settings
    previous = settings.ALLOW_PLACEHOLDER_AI
    settings.ALLOW_PLACEHOLDER_AI = True
    yield
    settings.ALLOW_PLACEHOLDER_AI = previous


def test_srt_and_vtt_parsing_with_speakers():
    """Verifies parsing of SRT and WebVTT formats with speaker attribution."""
    sample_srt = """1
00:00:01,000 --> 00:00:02,500
[Emeka]: Welcome to our channel.

2
00:00:02,600 --> 00:00:04,200
[Amina]: Thank you very much!
"""
    cues_srt = SubtitleParser.parse_srt(sample_srt)
    assert len(cues_srt) == 2
    assert cues_srt[0].start == 1.0
    assert cues_srt[0].end == 2.5
    assert cues_srt[0].text == "Welcome to our channel."
    assert cues_srt[0].speaker_name == "Emeka"
    assert cues_srt[1].speaker_name == "Amina"

    sample_vtt = """WEBVTT

1
00:01.000 --> 00:02.500
<v Emeka>Welcome to our channel.</v>

2
00:02.600 --> 00:04.200
<v Amina>Thank you very much!</v>
"""
    cues_vtt = SubtitleParser.parse_vtt(sample_vtt)
    assert len(cues_vtt) == 2
    assert cues_vtt[0].text == "Welcome to our channel."
    assert cues_vtt[0].speaker_name == "Emeka"


def test_multilingual_character_handling():
    """Verifies preservation of Yoruba, Hausa, and Igbo diacritics and special orthography."""
    multilingual_srt = """1
00:00:01,000 --> 00:00:03,000
[Yoruba]: Ẹ káàbọ̀ sí ilé wa, àkókò ti tó.

2
00:00:03,500 --> 00:00:05,500
[Hausa]: Barka da zuwa, ɓangaren yana da kyau.

3
00:00:06,000 --> 00:00:08,000
[Igbo]: Nnọọ, anyị na-akwado ụmụaka na ndị okenye.
"""
    cues = SubtitleParser.parse_srt(multilingual_srt)
    assert len(cues) == 3
    assert "Ẹ káàbọ̀" in cues[0].text
    assert "ɓangaren" in cues[1].text
    assert "Nnọọ" in cues[2].text
    assert "ụmụaka" in cues[2].text

    # Roundtrip via SRT export
    exported = CaptionExporter.to_srt(cues)
    assert "Ẹ káàbọ̀" in exported
    assert "ɓangaren" in exported
    assert "ụmụaka" in exported


def test_malformed_subtitle_and_xss_rejection():
    """Verifies that invalid timestamps raise SubtitleParseError and XSS tags are stripped."""
    # 1. Invalid timestamp (end before start)
    bad_srt = """1\n00:00:05,000 --> 00:00:02,000\nBroken timestamps\n"""
    with pytest.raises(SubtitleParseError):
        SubtitleParser.parse_srt(bad_srt)

    # 2. XSS and script tag sanitization
    xss_srt = """1\n00:00:01,000 --> 00:00:03,000\nHello <script>alert('hack')</script>world!\n"""
    cues = SubtitleParser.parse_srt(xss_srt)
    assert "<script>" not in cues[0].text
    assert "alert" not in cues[0].text
    assert "Hello world!" in cues[0].text


def test_caption_editor_operations():
    """Verifies add, split, merge, delete, update speaker and shift operations."""
    tl = TimelineData(
        duration_seconds=10.0,
        tracks=[
            Track(
                id="t_cap",
                name="Captions",
                type=TrackType.CAPTION,
                cues=[
                    CaptionCue(id="c1", start=1.0, end=4.0, text="First half second half", speaker_id="s1", speaker_name="Host"),
                    CaptionCue(id="c2", start=5.0, end=8.0, text="Ending remarks", speaker_id="s1", speaker_name="Host")
                ]
            )
        ]
    )

    # 1. Split cue c1 at 2.5s
    res = CaptionGenerator.split_cue(tl, "c1", 2.5)
    assert res is not None
    cue_a, cue_b = res
    assert cue_a.start == 1.0 and cue_a.end == 2.5
    assert cue_b.start == 2.5 and cue_b.end == 4.0
    assert len(tl.tracks[0].cues) == 3

    # 2. Merge cue_a and cue_b back
    merged = CaptionGenerator.merge_cues(tl, cue_a.id, cue_b.id)
    assert merged is not None
    assert merged.start == 1.0 and merged.end == 4.0
    assert len(tl.tracks[0].cues) == 2

    # 3. Add cue
    new_c = CaptionGenerator.add_cue(tl, 8.5, 9.5, "Outro logo", speaker_id="s2", speaker_name="Voiceover")
    assert len(tl.tracks[0].cues) == 3
    assert new_c.start == 8.5

    # 4. Delete cue
    deleted = CaptionGenerator.delete_cue(tl, "c2")
    assert deleted is True
    assert len(tl.tracks[0].cues) == 2

    # 5. Bulk update speaker name
    count = CaptionGenerator.update_speaker(tl, "s1", "Lead Anchor")
    assert count >= 1
    assert tl.tracks[0].cues[0].speaker_name == "Lead Anchor"

    # 6. Shift captions
    CaptionGenerator.shift_captions(tl, offset_seconds=0.5, after_time=1.0)
    assert tl.tracks[0].cues[0].start == 1.5


def test_translation_workflow_preserves_original():
    """Verifies that translation creates a distinct track and keeps original cues intact."""
    tl = TimelineData(
        duration_seconds=6.0,
        tracks=[
            Track(
                id="t_orig",
                name="English Captions",
                type=TrackType.CAPTION,
                language="en",
                is_original=True,
                cues=[
                    CaptionCue(id="c1", start=1.0, end=3.0, text="Welcome", speaker_name="Host"),
                    CaptionCue(id="c2", start=3.5, end=5.5, text="Thank you", speaker_name="Guest")
                ]
            )
        ]
    )

    # Translate to Yoruba
    yo_track = TranslationService.translate_track(tl, target_language="yo")
    assert len(tl.tracks) == 2
    assert yo_track.language == "yo"
    assert yo_track.is_original is False
    assert yo_track.source_track_id == "t_orig"
    assert len(yo_track.cues) == 2
    # Verify Yoruba translation
    assert "Ẹ káàbọ̀" in yo_track.cues[0].text
    assert "Ẹ ṣeé" in yo_track.cues[1].text
    # Timestamps & speakers match exactly
    assert yo_track.cues[0].start == 1.0 and yo_track.cues[0].end == 3.0
    assert yo_track.cues[0].speaker_name == "Host"

    # Verify original track was completely preserved
    orig = tl.tracks[0]
    assert orig.cues[0].text == "Welcome"


def test_caption_quality_checker():
    """Verifies automated quality control inspection for overlaps, speed, and line length."""
    # Test cues with: 1 overlap, 1 fast reading speed, 1 long line
    problem_cues = [
        CaptionCue(id="c1", start=1.0, end=3.0, text="This is line one."),
        CaptionCue(id="c2", start=2.5, end=4.0, text="This cue overlaps with cue one."),  # Overlap 0.5s
        CaptionCue(id="c3", start=5.0, end=5.5, text="This sentence is extraordinarily long and impossible to read in half a second!"),  # High CPS
        CaptionCue(id="c4", start=6.0, end=9.0, text="This is a ridiculously long single line of subtitle text that exceeds standard line width boundaries.")  # CPL > 42
    ]

    qc = CaptionQualityChecker.inspect(problem_cues, video_duration=10.0)
    assert qc["is_valid"] is False  # Has overlap
    assert qc["issues_summary"]["overlaps"] >= 1
    assert qc["issues_summary"]["speed_violations"] >= 1
    assert qc["issues_summary"]["length_violations"] >= 1
    assert qc["quality_score"] < 80


def test_burned_in_subtitle_rendering():
    """Verifies rendering an MP4 video with burned-in styled subtitles."""
    with tempfile.TemporaryDirectory() as temp_dir:
        clip_path = os.path.join(temp_dir, "base_video.mp4")
        subprocess.run([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:d=2.0:r=25",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2.0",
            "-c:v", "libx264", "-c:a", "aac",
            clip_path
        ], check=True, capture_output=True)

        out_path = os.path.join(temp_dir, "burned_in_output.mp4")
        tl = TimelineData(
            duration_seconds=2.0,
            canvas=CanvasConfig(width=320, height=240, fps=25),
            tracks=[
                Track(
                    id="v1",
                    name="Video",
                    type=TrackType.VIDEO,
                    order=0,
                    clips=[Clip(id="c_v", asset_id="a1", source_in=0.0, source_out=2.0, timeline_in=0.0, timeline_out=2.0)]
                ),
                Track(
                    id="cap1",
                    name="Subtitles",
                    type=TrackType.CAPTION,
                    order=1,
                    cues=[
                        CaptionCue(
                            id="cue1",
                            start=0.2,
                            end=1.8,
                            text="Burned in subtitle test",
                            style=CaptionStyle(font_size=20, color="#FFFFFF", outline_color="#000000")
                        )
                    ]
                )
            ]
        )

        out_info = FFmpegRenderEngine.render_timeline(
            timeline=tl,
            asset_file_map={"a1": clip_path},
            output_file_path=out_path,
            target_preset="ultrafast",
            target_crf=23
        )

        assert os.path.exists(out_path)
        # Verify decoding playability
        probe_res = subprocess.run(["ffmpeg", "-v", "error", "-i", out_path, "-f", "null", "-"], capture_output=True)
        assert probe_res.returncode == 0
        assert out_info["video_codec"] == "h264"

