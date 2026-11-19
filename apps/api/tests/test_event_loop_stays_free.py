"""
FFmpeg work started from async code must not freeze the API. Before, the inline ingestion/analysis/render paths
called blocking subprocess code directly on the event loop, so every other request (health checks, other users)
waited until it finished. With ENABLE_CELERY off, this is the path the hosted API actually uses.
"""
import ast
import asyncio
import re
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app

ROOT = Path(__file__).resolve().parents[2]  # apps/
SLOW_SECONDS = 1.0

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _slow(value):
    def fn(*args, **kwargs):
        time.sleep(SLOW_SECONDS)  # a blocking FFmpeg call
        return value
    return fn


class LoopLag:
    """
    Measures how late a 50 ms ticker runs. A blocked event loop cannot run it on time, so the lag
    approaches the length of the blocking call. (Measuring request latency instead does not work:
    a request issued while the loop is blocked is only sent after it frees up, so it looks fast.)
    """
    def __init__(self):
        self.max_lag = 0.0
        self._task = None

    async def __aenter__(self):
        async def ticker():
            while True:
                t = time.monotonic()
                await asyncio.sleep(0.05)
                self.max_lag = max(self.max_lag, time.monotonic() - t - 0.05)
        self._task = asyncio.create_task(ticker())
        await asyncio.sleep(0.1)
        return self

    async def __aexit__(self, *exc):
        self._task.cancel()


@pytest.mark.asyncio
async def test_event_loop_stays_responsive_while_ingestion_runs_inline():
    probe = {"duration": 1.0, "width": 10, "height": 10, "fps": 25.0, "video_codec": "h264",
             "audio_codec": None, "audio_sample_rate": None, "bitrate": 0, "raw_probe": {}}
    from apps.worker.src.media import ffmpeg_builder

    async with _client() as c:
        init = await c.post("/api/v1/assets/init-upload", json={
            "file_name": "a.png", "file_size_bytes": 100, "mime_type": "image/png", "project_id": ""})
        asset_id = init.json()["asset_id"]

        with patch.object(ffmpeg_builder.FFmpegEngine, "inspect", staticmethod(_slow(probe))), \
             patch.object(ffmpeg_builder.FFmpegEngine, "generate_thumbnail", staticmethod(_slow("t.jpg"))):
            async with LoopLag() as lag:
                res = await c.post(f"/api/v1/assets/upload-direct/{asset_id}",
                                   files={"file": ("a.png", PNG, "image/png")})

    assert res.status_code == 200 and res.json()["status"] == "ready"  # ingestion really ran the slow calls
    assert lag.max_lag < SLOW_SECONDS / 2, f"event loop was blocked for {lag.max_lag:.2f}s"


# ── Guard: blocking media calls in async code must be offloaded ──────────────

_BLOCKING_CLASSES = {"FFmpegEngine", "SilenceDetector", "SceneDetector", "NoiseReducer", "FFmpegRenderEngine"}


def test_no_async_function_calls_blocking_media_code_directly():
    offenders = []
    for base in (ROOT / "api" / "src", ROOT / "worker" / "src"):
        for path in base.rglob("*.py"):
            if "/media/" in str(path):
                continue  # the blocking implementations themselves
            tree = ast.parse(path.read_text())
            for fn in ast.walk(tree):
                if not isinstance(fn, ast.AsyncFunctionDef):
                    continue
                for node in ast.walk(fn):
                    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                            and isinstance(node.func.value, ast.Name) and node.func.value.id in _BLOCKING_CLASSES):
                        offenders.append(f"{path.relative_to(ROOT)}:{node.lineno} {node.func.value.id}.{node.func.attr}")
    assert not offenders, "wrap in `await run_blocking(Class.method, ...)`: " + ", ".join(offenders)
