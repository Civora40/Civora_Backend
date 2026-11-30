"""
Services for Task Execution, Evidence Linking, and SLA Tracking (Phase 7).
"""
import logging
from typing import Any, Dict, List, Optional
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from apps.access_control.models import SystemRoleSlug
from apps.audit.services import record_audit_event
from apps.projects.models import Project
from apps.projects.services import ensure_project_allows_field_submissions
from apps.users.models import User
from .models import Task, TaskAssignment, TaskCompletionEvidence, TaskPriority, TaskStatus

logger = logging.getLogger("civora.tasks")


def generate_task_code(project: Project) -> str:
    """Generate deterministic project-scoped code e.g. TSK-PRJ-0042."""
    count = Task.objects.filter(project=project).count() + 1
    return f"TSK-{project.code}-{count:04d}"


@transaction.atomic
def create_task(
    *,
    organization,
    project: Project,
    title: str,
    description: str = "",
    created_by: User,
    code: Optional[str] = None,
    priority: str = TaskPriority.MEDIUM,
    due_date: Optional[Any] = None,
    department=None,
    activity=None,
    requires_evidence: bool = True,
    assigned_user: Optional[User] = None,
    role_in_task: str = "owner",
) -> Task:
    """
    Creates an engineering task scoped to an active, approved project and assigns initial personnel.
    """
    ensure_project_allows_field_submissions(project)

    task_code = (code or "").strip()
    if not task_code:
        task_code = generate_task_code(project)

    if due_date is None:
        due_date = timezone.now() + timezone.timedelta(days=3)

    task = Task.objects.create(
        organization=organization,
        project=project,
        code=task_code,
        title=title,
        description=description,
        department=department,
        activity=activity,
        status=TaskStatus.PENDING,
        priority=priority,
        due_date=due_date,
        requires_evidence=requires_evidence,
        created_by=created_by,
    )

    if assigned_user:
        TaskAssignment.objects.create(
            organization=organization,
            project=project,
            task=task,
            assignee=assigned_user,
            assigned_by=created_by,
            role_in_task=role_in_task,
        )

    record_audit_event(
        action="tasks.created",
        target_type="Task",
        target_id=str(task.id),
        actor=created_by,
        organization=organization,
        project=project,
        metadata={"code": task.code, "title": task.title, "priority": task.priority},
    )

    return task


@transaction.atomic
def assign_task(
    *,
    task: Task,
    assignee: User,
    assigned_by: User,
    role_in_task: str = "owner",
) -> TaskAssignment:
    """Assigns or updates delegation for a project task."""
    assignment, created = TaskAssignment.objects.update_or_create(
        task=task,
        assignee=assignee,
        defaults={
            "organization": task.organization,
            "project": task.project,
            "assigned_by": assigned_by,
            "role_in_task": role_in_task,
            "is_active": True,
        },
    )

    record_audit_event(
        action="tasks.assigned",
        target_type="TaskAssignment",
        target_id=str(assignment.id),
        actor=assigned_by,
        organization=task.organization,
        project=task.project,
        metadata={"task_code": task.code, "assignee_email": assignee.email, "role": role_in_task},
    )

    return assignment


@transaction.atomic
def attach_task_completion_evidence(
    *,
    task: Task,
    submitted_by: User,
    submission=None,
    attachment=None,
    notes: str = "",
) -> TaskCompletionEvidence:
    """
    Attaches verifiable field evidence (Submission and/or Attachment) to a Task.
    Transitions task to 'submitted_for_verification'.
    """
    if submission and submission.project_id != task.project_id:
        raise ValidationError("Linked submission does not belong to the task's project.")
    if attachment and attachment.project_id != task.project_id:
        raise ValidationError("Linked attachment does not belong to the task's project.")

    evidence = TaskCompletionEvidence.objects.create(
        organization=task.organization,
        project=task.project,
        task=task,
        submission=submission,
        attachment=attachment,
        submitted_by=submitted_by,
        notes=notes,
        is_accepted=False,
    )

    if task.status in [TaskStatus.PENDING, TaskStatus.IN_PROGRESS, TaskStatus.OVERDUE]:
        task.status = TaskStatus.SUBMITTED_FOR_VERIFICATION
        task.save(update_fields=["status", "updated_at"])

    record_audit_event(
        action="tasks.evidence_attached",
        target_type="TaskCompletionEvidence",
        target_id=str(evidence.id),
        actor=submitted_by,
        organization=task.organization,
        project=task.project,
        metadata={"task_code": task.code, "notes": notes[:120]},
    )

    return evidence


@transaction.atomic
def complete_task_with_signoff(
    *,
    task: Task,
    verified_by: User,
    acceptance_notes: str = "",
) -> Task:
    """
    Formally completes a task with verified engineering sign-off.
    Requires that if requires_evidence is True, valid evidence exists.
    """
    if task.requires_evidence:
        evidence_count = task.completion_evidence.count()
        if evidence_count == 0:
            raise ValidationError(
                "Cannot mark task complete: this task requires completion evidence (field submission or attachment)."
            )

    task.completion_evidence.filter(is_accepted=False).update(
        is_accepted=True,
        reviewed_by=verified_by,
        reviewed_at=timezone.now(),
    )

    task.status = TaskStatus.COMPLETED
    task.completed_at = timezone.now()
    task.verified_by = verified_by
    task.acceptance_notes = acceptance_notes or "Engineering sign-off confirmed based on field evidence."
    task.save(update_fields=["status", "completed_at", "verified_by", "acceptance_notes", "updated_at"])

    record_audit_event(
        action="tasks.completed_verified",
        target_type="Task",
        target_id=str(task.id),
        actor=verified_by,
        organization=task.organization,
        project=task.project,
        metadata={"task_code": task.code, "acceptance_notes": task.acceptance_notes},
    )

    return task


def detect_and_update_overdue_tasks(project: Optional[Project] = None) -> int:
    """
    Scans for tasks whose due_date has elapsed while still pending or in progress,
    and updates their status to 'overdue'.
    """
    now = timezone.now()
    qs = Task.objects.filter(
        status__in=[TaskStatus.PENDING, TaskStatus.IN_PROGRESS],
        due_date__lt=now,
    )
    if project:
        qs = qs.filter(project=project)

    count = qs.update(status=TaskStatus.OVERDUE, updated_at=now)
    if count > 0:
        logger.info(f"Updated {count} overdue tasks.")
    return count
