"""
Uploads that a browser can already play must not wait for a proxy re-encode (it took the live server
many minutes and left uploads stuck on "processing"). Files a browser cannot play well still get one.
"""
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from apps.worker.src.media.ffmpeg_builder import FFmpegEngine
from apps.worker.src.media.playback import browser_can_play_directly


def _make(path, size="320x568", codec_args=("-c:v", "libx264", "-pix_fmt", "yuv420p"), dur=1, audio=True):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=duration={dur}:size={size}:rate=25"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}", "-c:a", "aac"]
    subprocess.run(cmd + list(codec_args) + [str(path)], check=True, capture_output=True)
    return str(path)


# ---------------------------------------------------------------- the rule, on real probes
def test_a_typical_phone_upload_plays_directly(tmp_path):
    """Portrait H.264 MP4, like the upload that got stuck (664x1280)."""
    assert browser_can_play_directly(FFmpegEngine.inspect(_make(tmp_path / "phone.mp4", size="664x1280")))


def test_large_frames_still_get_a_proxy(tmp_path):
    assert not browser_can_play_directly(FFmpegEngine.inspect(_make(tmp_path / "big.mp4", size="2560x1440")))


def test_ten_bit_h264_still_gets_a_proxy(tmp_path):
    path = _make(tmp_path / "10bit.mp4", codec_args=("-c:v", "libx264", "-pix_fmt", "yuv420p10le"))
    assert not browser_can_play_directly(FFmpegEngine.inspect(path))


def test_non_h264_codecs_still_get_a_proxy(tmp_path):
    path = _make(tmp_path / "mpeg4.mp4", codec_args=("-c:v", "mpeg4",))
    assert not browser_can_play_directly(FFmpegEngine.inspect(path))


def test_h264_in_mkv_still_gets_a_proxy(tmp_path):
    """Safari will not open MKV even though the codec inside is fine."""
    assert not browser_can_play_directly(FFmpegEngine.inspect(_make(tmp_path / "c.mkv")))


def test_very_high_bitrate_still_gets_a_proxy(tmp_path):
    info = FFmpegEngine.inspect(_make(tmp_path / "phone.mp4"))
    info["bitrate"] = 60_000_000
    assert not browser_can_play_directly(info)


def test_audio_only_never_gets_a_video_proxy():
    assert browser_can_play_directly({"video_codec": None, "audio_codec": "aac"})


# ---------------------------------------------------------------- the pipeline
class _Result:
    def __init__(self, obj):
        self._obj = obj

    def scalar_one_or_none(self):
        return self._obj


class _Session:
    def __init__(self, asset, job):
        self._answers = [asset, job]

    async def execute(self, _stmt):
        return _Result(self._answers.pop(0))

    async def commit(self):
        pass

    async def close(self):
        pass


class _Storage:
    def __init__(self, source):
        self.source, self.saved = source, []

    async def download_to_file(self, _key, dest):
        shutil.copy(self.source, dest)

    async def save_local_file(self, key, path, content_type=None):
        assert os.path.getsize(path) > 0
        self.saved.append(key)


async def _ingest(source, monkeypatch):
    from apps.worker.src.tasks import ingest
    storage = _Storage(source)
    monkeypatch.setattr(ingest, "get_storage_service", lambda: storage)
    proxies = []
    real = FFmpegEngine.generate_proxy
    monkeypatch.setattr(FFmpegEngine, "generate_proxy",
                        staticmethod(lambda *a, **kw: (proxies.append(a), real(*a, **kw))[1]))
    asset = SimpleNamespace(id="a1", project_id="p1", file_name=os.path.basename(source), mime_type="video/mp4",
                            storage_key="projects/p1/raw/x", status="processing", error_message=None)
    job = SimpleNamespace(id="j1", status="queued", progress_percentage=0, result_data={}, error_message=None)
    await ingest.run_ingestion_logic("a1", "j1", session=_Session(asset, job))
    return asset, job, storage, proxies


@pytest.mark.asyncio
async def test_a_playable_upload_is_ready_without_making_a_proxy(tmp_path, monkeypatch):
    asset, job, storage, proxies = await _ingest(_make(tmp_path / "phone.mp4", size="664x1280", dur=2), monkeypatch)
    assert asset.status == "ready", asset.error_message
    assert job.status == "completed"
    assert proxies == []
    assert asset.proxy_storage_key is None           # the API then serves the original file
    assert asset.duration_seconds == pytest.approx(2.0, abs=0.2)
    assert (asset.width, asset.height) == (664, 1280)
    assert asset.thumbnail_storage_key and asset.waveform_storage_key
    assert not any("/proxies/" in k for k in storage.saved)


@pytest.mark.asyncio
async def test_an_unplayable_upload_still_gets_its_proxy(tmp_path, monkeypatch):
    asset, job, storage, proxies = await _ingest(_make(tmp_path / "big.mp4", size="2560x1440"), monkeypatch)
    assert asset.status == "ready", asset.error_message
    assert len(proxies) == 1
    assert asset.proxy_storage_key and "/proxies/" in asset.proxy_storage_key
