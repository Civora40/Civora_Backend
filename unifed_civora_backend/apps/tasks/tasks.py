"""
Celery asynchronous tasks for Task Management & Overdue Detection (Phase 7).
"""
import logging
from celery import shared_task
from .services import detect_and_update_overdue_tasks

logger = logging.getLogger("civora.tasks.celery")


@shared_task(name="tasks.check_overdue_tasks_job")
def check_overdue_tasks_job() -> int:
    """Periodic Celery job to scan and flag overdue engineering tasks."""
    logger.info("Executing scheduled overdue tasks check...")
    updated = detect_and_update_overdue_tasks()
    logger.info(f"Overdue task check completed. {updated} tasks marked overdue.")
    return updated
