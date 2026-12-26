"""Background job runner. Redis passes jobs; Postgres stays the record of truth."""

from celery import Celery

from app.settings import get_settings

celery = Celery(
    "document-assistant",
    broker=get_settings().redis_url.get_secret_value() or None,
    include=["app.ingest.tasks"],
)
celery.conf.update(
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_soft_time_limit=40 * 60,
    broker_transport_options={"socket_timeout": 5, "socket_connect_timeout": 5},
    worker_hijack_root_logger=False,
    broker_connection_retry_on_startup=True,
    task_serializer="json",
    accept_content=["json"],
    # Run by the worker itself (--beat). A turn missed while it is busy is dropped.
    beat_schedule={
        "requeue-stuck": {
            "task": "ingest.requeue_stuck",
            "schedule": 300,
            "options": {"expires": 240},
        }
    },
)
