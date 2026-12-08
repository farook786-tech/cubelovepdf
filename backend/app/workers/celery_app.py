from celery import Celery
from celery.schedules import crontab

from app.config import settings

celery_app = Celery(
    "cubelovepdf",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_BROKER_URL,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_always_eager=settings.CELERY_TASK_ALWAYS_EAGER,
    task_eager_propagates=True,
    task_time_limit=settings.JOB_TIME_LIMIT_SECONDS,
    task_soft_time_limit=max(settings.JOB_TIME_LIMIT_SECONDS - 15, 30),
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    beat_schedule={
        "hourly-expired-cleanup": {
            "task": "app.workers.tasks.cleanup_expired_files",
            "schedule": crontab(minute=0),
        }
    },
)
