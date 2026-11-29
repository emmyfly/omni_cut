"""
Video formats phones and messaging apps commonly produce must upload, and must play in the editor.

Many Android phones and WhatsApp save .3gp files, often with AMR sound, which browsers cannot play;
those need the preview copy (proxy) even when the picture is browser-friendly H.264.
"""
import shutil
import subprocess
from pathlib import Path

import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.worker.src.media.ffmpeg_builder import FFmpegEngine
from apps.worker.src.media.playback import browser_can_play_directly


def _make(path, audio_args, extra=()):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=duration=2:size=320x240:rate=15",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         *audio_args, *extra, str(path)],
        check=True, capture_output=True,
    )
    return path


AAC = ["-c:a", "aac"]

# A real H.264 + AMR-NB .3gp (2 s, 35 KB). Committed because many ffmpeg builds (CI's included) can decode
# AMR but cannot encode it; the server only ever needs to decode it.
AMR_FIXTURE = Path(__file__).parent / "fixtures" / "whatsapp_h264_amr.3gp"


def _amr_3gp(path):
    shutil.copy(AMR_FIXTURE, path)
    return path


@pytest.mark.asyncio
@pytest.mark.parametrize("file_name, mime", [
    ("VID-20261129-WA0001.3gp", "video/3gpp"),
    ("clip.3g2", "video/3gpp2"),
    ("clip.m4v", "video/x-m4v"),
    ("clip.avi", "video/x-msvideo"),
    ("CLIP.3GP", "video/3gpp"),
])
async def test_phone_video_types_are_accepted_for_upload(file_name, mime):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = (await c.post("/api/v1/projects", json={"title": "Phone formats"})).json()["id"]
        res = await c.post("/api/v1/assets/init-upload", json={
            "project_id": project_id, "file_name": file_name, "file_size_bytes": 1_000_000, "mime_type": mime})
    assert res.status_code == 200, res.text


def test_a_3gp_with_amr_sound_still_gets_a_browser_playable_preview(tmp_path):
    info = FFmpegEngine.inspect(str(_amr_3gp(tmp_path / "a.3gp")))
    assert info["video_codec"] == "h264" and info["audio_codec"] == "amr_nb"
    assert not browser_can_play_directly(info)


def test_a_3gp_with_aac_sound_plays_as_it_is(tmp_path):
    info = FFmpegEngine.inspect(str(_make(tmp_path / "b.3gp", AAC)))
    assert browser_can_play_directly(info)


def test_an_mp4_with_sound_browsers_cannot_play_gets_a_preview(tmp_path):
    info = FFmpegEngine.inspect(str(_make(tmp_path / "c.mp4", ["-c:a", "pcm_s16le"], extra=["-f", "mov"])))
    assert info["audio_codec"] == "pcm_s16le"
    assert not browser_can_play_directly(info)


@pytest.mark.asyncio
async def test_a_whatsapp_style_3gp_uploads_and_is_ready_with_sound(tmp_path):
    path = _amr_3gp(tmp_path / "VID-WA0002.3gp")
    data = path.read_bytes()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = (await c.post("/api/v1/projects", json={"title": "WhatsApp clip"})).json()["id"]
        init = await c.post("/api/v1/assets/init-upload", json={
            "project_id": project_id, "file_name": path.name, "file_size_bytes": len(data), "mime_type": "video/3gpp"})
        assert init.status_code == 200, init.text
        up = await c.post(f"/api/v1/assets/upload-direct/{init.json()['asset_id']}",
                          files={"file": (path.name, data, "video/3gpp")})
    assert up.status_code == 200, up.text
    asset = up.json()
    assert asset["status"] == "ready", asset.get("error_message")
    assert asset["duration_seconds"] == pytest.approx(2.0, abs=0.3)
    assert asset["audio_codec"] == "amr_nb"
    assert "/proxies/" in (asset["proxy_url"] or "")      # the editor plays the preview copy, which has AAC sound
    assert asset["waveform_data"] is not None
