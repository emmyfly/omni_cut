"""
Every external process (FFmpeg, ffprobe) must run with a hard timeout, be killed completely on timeout or
cancellation, and never accumulate unbounded output. The streaming runner must enforce the deadline and
cancellation even when the process prints nothing (the old render loop blocked on stderr and could not).
"""
import os
import re
import sys
import time
import subprocess
from pathlib import Path

import pytest

from apps.worker.src.media.errors import FFmpegError, FFmpegTimeout, ProcessCancelled
from apps.worker.src.media.process_runner import run_process, stream_process

PY = sys.executable


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_dead(pid: int, seconds: float = 3.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return not _alive(pid)


# ── run_process ───────────────────────────────────────────────────────────────

def test_run_process_returns_output():
    res = run_process([PY, "-c", "print('hello')"], timeout=10, text=True)
    assert res.returncode == 0 and res.stdout.strip() == "hello"


def test_run_process_raises_called_process_error_with_stderr():
    with pytest.raises(subprocess.CalledProcessError) as exc:
        run_process([PY, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"], timeout=10, text=True)
    assert exc.value.returncode == 3 and "boom" in exc.value.stderr


def test_run_process_check_false_returns_nonzero_result():
    res = run_process([PY, "-c", "import sys; sys.exit(4)"], timeout=10, check=False)
    assert res.returncode == 4


def test_run_process_timeout_raises_ffmpeg_timeout_and_kills_the_child(tmp_path: Path):
    pidfile = tmp_path / "pid"
    code = f"import os,time; open(r'{pidfile}','w').write(str(os.getpid())); time.sleep(60)"
    started = time.monotonic()
    with pytest.raises(FFmpegTimeout):
        run_process([PY, "-c", code], timeout=1.0)
    assert time.monotonic() - started < 5
    assert isinstance(FFmpegTimeout("x"), FFmpegError)
    assert _wait_dead(int(pidfile.read_text()))


def test_run_process_timeout_also_kills_grandchildren(tmp_path: Path):
    pidfile = tmp_path / "grandchild.pid"
    code = (
        "import subprocess,sys,time;"
        f"p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
        f"open(r'{pidfile}','w').write(str(p.pid)); time.sleep(60)"
    )
    with pytest.raises(FFmpegTimeout):
        run_process([PY, "-c", code], timeout=1.5)
    assert _wait_dead(int(pidfile.read_text()))


# ── stream_process ────────────────────────────────────────────────────────────

def test_stream_process_enforces_the_deadline_when_the_process_prints_nothing():
    started = time.monotonic()
    with pytest.raises(FFmpegTimeout):
        stream_process([PY, "-c", "import time; time.sleep(60)"], timeout=1.0)
    assert time.monotonic() - started < 5  # the old loop would block here indefinitely


def test_stream_process_can_be_cancelled_while_the_process_is_silent():
    t0 = time.monotonic()
    with pytest.raises(ProcessCancelled):
        stream_process(
            [PY, "-c", "import time; time.sleep(60)"],
            timeout=30,
            should_cancel=lambda: time.monotonic() - t0 > 0.5,
        )
    assert time.monotonic() - t0 < 5


def test_stream_process_delivers_lines_in_order_and_keeps_a_bounded_tail():
    seen = []
    code = "import sys\nfor i in range(1000): sys.stderr.write(f'line {i}\\n')"
    rc, tail = stream_process([PY, "-c", code], timeout=20, on_line=seen.append, tail_lines=50)
    assert rc == 0
    assert [s.strip() for s in seen[:3]] == ["line 0", "line 1", "line 2"]
    assert len(seen) == 1000
    assert len(tail) == 50 and tail[-1].strip() == "line 999"


def test_stream_process_reports_a_nonzero_exit_with_the_last_lines():
    rc, tail = stream_process([PY, "-c", "import sys; sys.stderr.write('boom\\n'); sys.exit(3)"], timeout=10)
    assert rc == 3 and any("boom" in line for line in tail)


def test_stream_process_kills_the_process_on_timeout(tmp_path: Path):
    pidfile = tmp_path / "pid"
    code = f"import os,time; open(r'{pidfile}','w').write(str(os.getpid())); time.sleep(60)"
    with pytest.raises(FFmpegTimeout):
        stream_process([PY, "-c", code], timeout=1.0)
    assert _wait_dead(int(pidfile.read_text()))


# ── Guard: nothing may bypass the runner ──────────────────────────────────────

def test_no_module_starts_processes_without_the_runner():
    root = Path(__file__).resolve().parents[2]  # apps/
    allowed = {root / "worker" / "src" / "media" / "process_runner.py"}
    pattern = re.compile(r"\b(subprocess\.(run|Popen|call|check_call|check_output)|os\.system|os\.popen)\s*\(")
    offenders = []
    for path in root.rglob("*.py"):
        if "/tests/" in str(path) or path in allowed:
            continue
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            if pattern.search(line) and not line.lstrip().startswith("#"):
                offenders.append(f"{path.relative_to(root)}:{lineno}")
    assert not offenders, "start processes through process_runner.run_process / stream_process: " + ", ".join(offenders)
