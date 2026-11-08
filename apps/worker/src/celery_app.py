import os
import logging
from typing import Optional
from celery import Celery
from celery.signals import after_setup_logger, after_setup_task_logger
from apps.worker.src.config import worker_settings
from apps.api.src.core.logging_sanitizer import SecretRedactionFilter

def _normalize_rediss_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return url
    if url.startswith("rediss://") and "ssl_cert_reqs" not in url:
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}ssl_cert_reqs=CERT_NONE"
    return url

broker_url = _normalize_rediss_url(worker_settings.CELERY_BROKER_URL or worker_settings.REDIS_URL)
backend_url = _normalize_rediss_url(worker_settings.CELERY_RESULT_BACKEND or worker_settings.REDIS_URL)

celery_app = Celery(
    "omnicut_worker",
    broker=broker_url,
    backend=backend_url,
    include=[
        "apps.worker.src.tasks.ingest",
        "apps.worker.src.tasks.render",
        "apps.worker.src.tasks.analyze",
        "apps.worker.src.tasks.video_gen",
    ]
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_routes={
        "apps.worker.src.tasks.ingest.*": {"queue": worker_settings.QUEUE_INGEST},
        "apps.worker.src.tasks.render.*": {"queue": worker_settings.QUEUE_RENDER},
        "apps.worker.src.tasks.analyze.*": {"queue": worker_settings.QUEUE_ANALYZE},
        "apps.worker.src.tasks.video_gen.*": {"queue": worker_settings.QUEUE_VIDEO_GEN},
    },
    worker_concurrency=worker_settings.WORKER_CONCURRENCY,
    worker_prefetch_multiplier=worker_settings.WORKER_PREFETCH_MULTIPLIER,
    task_acks_late=worker_settings.TASK_ACKS_LATE,
    task_reject_on_worker_lost=worker_settings.TASK_REJECT_ON_WORKER_LOST,
    task_time_limit=worker_settings.TASK_TIME_LIMIT,
    task_soft_time_limit=worker_settings.TASK_SOFT_TIME_LIMIT,
    worker_max_tasks_per_child=worker_settings.WORKER_MAX_TASKS_PER_CHILD,
    worker_max_memory_per_child=worker_settings.WORKER_MAX_MEMORY_PER_CHILD_KB,
    result_expires=86400,
    broker_transport_options={
        "visibility_timeout": 3600,
        "max_retries": 5,
    },
    redis_socket_timeout=5.0,
    redis_retry_on_timeout=True,
)


# ------------------------------------------------------------------------------
# Celery Worker Observability & Secret Redaction (AI-V6 Phase 4.1.1 F-12)
# ------------------------------------------------------------------------------

def _attach_redaction_filter(target_logger: Optional[logging.Logger] = None) -> None:
    """Attaches SecretRedactionFilter to the given logger and its handlers idempotently."""
    if not target_logger:
        return
    if not any(isinstance(f, SecretRedactionFilter) for f in target_logger.filters):
        target_logger.addFilter(SecretRedactionFilter())
    for h in list(target_logger.handlers):
        if not any(isinstance(f, SecretRedactionFilter) for f in h.filters):
            h.addFilter(SecretRedactionFilter())


@after_setup_logger.connect
def on_after_setup_celery_logger(logger=None, **kwargs) -> None:
    """Ensures Celery main worker logger redacts secrets."""
    _attach_redaction_filter(logger)
    _attach_redaction_filter(logging.getLogger())


@after_setup_task_logger.connect
def on_after_setup_celery_task_logger(logger=None, **kwargs) -> None:
    """Ensures Celery task logger redacts secrets."""
    _attach_redaction_filter(logger)


# Immediate initialization for module import and test environments
for _logger_name in ("celery", "celery.task", "celery.worker", "apps.worker"):
    _attach_redaction_filter(logging.getLogger(_logger_name))
_attach_redaction_filter(logging.getLogger())

