"""
A broad `except Exception` may not swallow the error silently. It must log, re-raise, or be listed here with the
reason it is harmless. Silent handlers are how an outage turns into an empty list, a "file missing" message or an
unlocked budget check without anyone noticing.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # apps/

# "path::function": why a silent handler there is acceptable.
ALLOWED_SILENT = {
    "api/src/ai/providers/google_omni_provider.py::_handle_error_response": "falls back to the raw text when the error body is not JSON",
    "api/src/ai/providers/google_omni_provider.py::_execute_request": "falls back to the raw text when the response body is not JSON",
    "api/src/ai/providers/runway_video_provider.py::_handle_error_response": "falls back to the raw text when the error body is not JSON",
    "api/src/ai/providers/runway_video_provider.py::_execute_request": "falls back to the raw text when the response body is not JSON",
    "api/src/ai/providers/runway_video_provider.py::get_job_result": "defaults the output size when the ratio string cannot be parsed",
    "api/src/api/v1/ai_video.py::save_generation_to_library": "defaults the resolution when it cannot be parsed",
    "api/src/api/v1/observability.py::get_system_metrics": "memory figures are optional (/proc/meminfo may not exist)",
    "api/src/core/config.py::parse_cors_origins": "falls through to comma-separated parsing when the value is not JSON",
    "api/src/core/logging_sanitizer.py::filter": "a logging filter must never raise",
    "api/src/core/security.py::verify_password": "a malformed hash simply does not match",
    "api/src/core/security.py::get_or_create_guest_user": "two requests creating the guest at once: roll back and read the winner's row",
    "api/src/db/session.py::describe_db_failure": "diagnostic text only; an unparseable URL just omits the host",
    "api/src/main.py::lifespan": "shutdown: a reaper that will not stop is cancelled instead",
    "worker/src/media/ingestion.py::_generate_mock_test_mp4": "falls back to a static byte string when ffmpeg cannot make a test clip",
    "worker/src/media/worker_manager.py::<module>": "optional import with an environment-variable default",
    "worker/src/tasks/analyze.py::_get_db_session": "detects whether a test database override is installed",
    "worker/src/tasks/render.py::_get_db_session": "detects whether a test database override is installed",
    "worker/src/tasks/video_gen.py::_get_db_session": "detects whether a test database override is installed",
}

LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical"}


def _is_broad(handler: ast.ExceptHandler) -> bool:
    t = handler.type
    if t is None:
        return True
    names = [e for e in (t.elts if isinstance(t, ast.Tuple) else [t])]
    return any(isinstance(n, ast.Name) and n.id in ("Exception", "BaseException") for n in names)


def _handles_loudly(handler: ast.ExceptHandler) -> bool:
    for stmt in handler.body:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Raise):
                return True
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in LOG_METHODS:
                return True
    return False


def _silent_handlers():
    found = {}
    for path in sorted(ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if "/tests/" in f"/{rel}" or "/src/" not in f"/{rel}":
            continue
        tree = ast.parse(path.read_text())
        parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and _is_broad(node) and not _handles_loudly(node):
                fn = node
                while fn in parents and not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    fn = parents[fn]
                name = getattr(fn, "name", "<module>")
                found.setdefault(f"{rel}::{name}", []).append(node.lineno)
    return found


def test_no_broad_exception_handler_is_silent_unless_it_is_listed_with_a_reason():
    unexpected = {k: v for k, v in _silent_handlers().items() if k not in ALLOWED_SILENT}
    assert not unexpected, (
        "These `except Exception` handlers neither log nor re-raise. Log the error (logger.warning/exception), "
        "re-raise, or add the function to ALLOWED_SILENT with the reason it is harmless: "
        + "; ".join(f"{k} (line {', '.join(map(str, v))})" for k, v in unexpected.items())
    )


def test_the_allowlist_has_no_stale_entries():
    silent = _silent_handlers()
    stale = [k for k in ALLOWED_SILENT if k not in silent]
    assert not stale, f"Remove these from ALLOWED_SILENT, they are no longer silent or no longer exist: {stale}"
