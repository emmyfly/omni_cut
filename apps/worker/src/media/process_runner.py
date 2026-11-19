"""
The only place in the codebase that starts external processes (FFmpeg, ffprobe).

Every process runs with a hard time limit, in its own process group so that a kill takes children down
too, and with bounded memory for the output we keep. Callers never call subprocess directly; a test
(test_no_module_starts_processes_without_the_runner) fails if anything does.
"""
import collections
import os
import queue
import signal
import subprocess
import threading
import time
from typing import Callable, List, Optional, Sequence, Tuple

from apps.worker.src.media.errors import FFmpegTimeout, ProcessCancelled

# Upper bounds, deliberately generous: they exist to stop a hung process, not to tune performance.
PROBE_TIMEOUT = 30.0
THUMBNAIL_TIMEOUT = 60.0
KEYFRAME_TIMEOUT = 120.0
WAVEFORM_TIMEOUT = 300.0
ANALYSIS_TIMEOUT = 600.0      # silence and scene scans
DENOISE_TIMEOUT = 900.0
PROXY_TIMEOUT = 1800.0


def _kill_group(proc: subprocess.Popen) -> None:
    """SIGKILL the process and everything it started."""
    try:
        if hasattr(os, "killpg"):
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:  # pragma: no cover - non-POSIX
            proc.kill()
    except (ProcessLookupError, PermissionError):
        pass


def _name(cmd: Sequence[str]) -> str:
    return os.path.basename(str(cmd[0])) if cmd else "process"


def run_process(
    cmd: Sequence[str],
    *,
    timeout: float,
    check: bool = True,
    text: bool = False,
    capture_stdout: bool = True,
    capture_stderr: bool = True,
) -> subprocess.CompletedProcess:
    """
    subprocess.run with a mandatory timeout and a full kill on timeout or interruption.
    Raises FFmpegTimeout on timeout and subprocess.CalledProcessError on a failing exit when check=True.
    """
    proc = subprocess.Popen(
        list(cmd),
        stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL,
        stderr=subprocess.PIPE if capture_stderr else subprocess.DEVNULL,
        text=text,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        proc.communicate()  # reap
        raise FFmpegTimeout(f"{_name(cmd)} timed out after {timeout:.0f}s")
    except BaseException:
        _kill_group(proc)
        proc.communicate()
        raise

    if check and proc.returncode != 0:
        raise subprocess.CalledProcessError(proc.returncode, list(cmd), output=out, stderr=err)
    return subprocess.CompletedProcess(list(cmd), proc.returncode, out, err)


_NOTHING = object()  # "no line arrived within the poll interval"


def stream_process(
    cmd: Sequence[str],
    *,
    timeout: float,
    on_line: Optional[Callable[[str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
    tail_lines: int = 50,
    poll_interval: float = 0.25,
) -> Tuple[int, List[str]]:
    """
    Runs a long process (an encode) while reading its stderr line by line, e.g. for progress.

    The deadline and the cancellation check run every `poll_interval` whether or not the process prints
    anything, so a stalled process can still be timed out and cancelled. Only the last `tail_lines` lines
    are kept. Returns (exit_code, tail). Raises FFmpegTimeout or ProcessCancelled after killing the process.
    """
    proc = subprocess.Popen(
        list(cmd),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    lines: "queue.Queue[Optional[str]]" = queue.Queue()

    def pump() -> None:
        try:
            for line in proc.stderr:
                lines.put(line)
        finally:
            lines.put(None)  # end of stream

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()

    tail: "collections.deque[str]" = collections.deque(maxlen=tail_lines)
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                item = lines.get(timeout=poll_interval)
            except queue.Empty:
                item = _NOTHING
            if item is None:
                break
            if item is not _NOTHING:
                tail.append(item)
                if on_line:
                    on_line(item)
            if should_cancel and should_cancel():
                _kill_group(proc)
                raise ProcessCancelled(f"{_name(cmd)} cancelled")
            if time.monotonic() > deadline:
                _kill_group(proc)
                raise FFmpegTimeout(f"{_name(cmd)} timed out after {timeout:.0f}s")

        # stderr closed: the process has exited or is about to
        try:
            proc.wait(timeout=max(1.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            raise FFmpegTimeout(f"{_name(cmd)} timed out after {timeout:.0f}s")
        return proc.returncode, list(tail)
    finally:
        if proc.poll() is None:
            _kill_group(proc)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover
            pass
        reader.join(timeout=2)
        if proc.stderr:
            proc.stderr.close()
