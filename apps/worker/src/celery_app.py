import os
from celery import Celery
from apps.api.src.core.config import settings

celery_app = Celery(
    "omnicut_worker",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=[
        "apps.worker.src.tasks.ingest",
        "apps.worker.src.tasks.render",
        "apps.worker.src.tasks.analyze",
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
        "apps.worker.src.tasks.ingest.*": {"queue": "ingest"},
        "apps.worker.src.tasks.render.*": {"queue": "render"},
        "apps.worker.src.tasks.analyze.*": {"queue": "analyze"},
    },
    worker_prefetch_multiplier=1,
    task_acks_late=True,
)

