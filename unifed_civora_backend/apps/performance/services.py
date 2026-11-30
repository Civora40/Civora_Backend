"""
Performance calculation engines, policy management, and exception handling (Phase 7).
"""
import decimal
import logging
from typing import Any, Dict, List, Optional
from django.db import transaction
from django.db.models import Avg, Count, Q
from django.utils import timezone
from apps.access_control.models import SystemRoleSlug
from apps.audit.services import record_audit_event
from apps.projects.models import Project
from apps.submissions.models import Submission, SubmissionStatus
from apps.tasks.models import Task, TaskPriority, TaskStatus
from apps.users.models import User
from .models import (
    ExceptionType,
    PerformanceException,
    PerformanceSummary,
    ReportingCadence,
    ReportingPolicy,
    ThresholdStatus,
)

logger = logging.getLogger("civora.performance")


def get_or_create_default_policy(organization) -> ReportingPolicy:
    """Ensures organization has an active reporting policy configured."""
    policy = ReportingPolicy.objects.filter(organization=organization, is_active=True).first()
    if not policy:
        default_cadences = {
            "Lead Structural Engineer": ReportingCadence.DAILY,
            "Resident Project Engineer": ReportingCadence.DAILY,
            "Site Quality Engineer": ReportingCadence.DAILY,
            "Materials Quality Engineer": ReportingCadence.TWICE_WEEKLY,
            "Geotechnical Specialist": ReportingCadence.TWICE_WEEKLY,
            "Site Supervisor": ReportingCadence.DAILY,
            "Health & Safety Lead": ReportingCadence.WEEKLY,
            "Project Engineer": ReportingCadence.DAILY,
        }
        approved_exceptions = [
            ExceptionType.APPROVED_LEAVE,
            ExceptionType.SITE_CLOSURE,
            ExceptionType.REASSIGNED_DUTY,
            ExceptionType.WEATHER_DELAY,
            ExceptionType.DATA_CORRECTION,
            ExceptionType.OTHER,
        ]
        policy = ReportingPolicy.objects.create(
            organization=organization,
            name="Civora Unified Field Reporting Policy",
            compliance_threshold_percent=decimal.Decimal("80.00"),
            cadence_by_role=default_cadences,
            approved_exception_types=approved_exceptions,
            version="v2.4-Audited",
            effective_date=timezone.now().date(),
            is_active=True,
            is_client_proposed_guideline=True,
        )
    return policy


def get_required_periods_for_cadence(cadence: str) -> int:
    """Calculates weekly required submittal slots based on expected cadence."""
    if cadence == ReportingCadence.DAILY:
        return 6  # 6-day construction week (Mon - Sat)
    elif cadence == ReportingCadence.TWICE_WEEKLY:
        return 2
    elif cadence == ReportingCadence.WEEKLY:
        return 1
    elif cadence == ReportingCadence.BIWEEKLY:
        return 1
    return 6


def calculate_reporting_compliance(
    *,
    personnel: User,
    project: Project,
    period: str,
    policy: Optional[ReportingPolicy] = None,
) -> Dict[str, Any]:
    """
    Computes reporting compliance %:
    Formula: (Qualifying Periods Completed / Eligible Required Periods) * 100
    Denominator: Max(1, Required Periods - Approved Exceptions)
    Anti-Gaming: Max 1 qualifying slot counted per calendar day.
    """
    if policy is None:
        policy = get_or_create_default_policy(project.organization)

    membership_role = None
    first_mem = personnel.organization_memberships.filter(organization=project.organization).first()
    if first_mem and first_mem.role:
        membership_role = first_mem.role.slug

    cadence = (
        policy.cadence_by_role.get(personnel.job_title)
        or (policy.cadence_by_role.get(membership_role) if membership_role else None)
        or ReportingCadence.DAILY
    )
    required_periods = get_required_periods_for_cadence(cadence)

    # Fetch approved exceptions for personnel & period
    exceptions_qs = PerformanceException.objects.filter(
        project=project,
        personnel=personnel,
        period=period,
    )
    approved_exceptions_count = sum(e.excluded_periods_count for e in exceptions_qs)
    eligible_periods = max(1, required_periods - approved_exceptions_count)

    # Fetch qualifying field submissions
    subs_qs = Submission.objects.filter(
        project=project,
    ).filter(
        Q(submitted_by=personnel) | Q(submitter_identifier=personnel.email) | Q(submitter_identifier=personnel.phone_number)
    ).exclude(
        status=SubmissionStatus.REJECTED
    )

    # Group submissions by created date to enforce anti-gaming flood prevention
    unique_dates = set()
    qualifying_submission_ids = []
    for s in subs_qs.order_by("created_at"):
        date_str = s.created_at.strftime("%Y-%m-%d")
        if date_str not in unique_dates:
            unique_dates.add(date_str)
            qualifying_submission_ids.append(str(s.id))

    qualifying_periods_completed = min(eligible_periods, len(unique_dates))
    missing_periods = max(0, eligible_periods - qualifying_periods_completed)

    compliance_percentage = min(
        100.0,
        round((qualifying_periods_completed / eligible_periods) * 100, 2),
    )

    return {
        "required_periods": required_periods,
        "qualifying_periods_completed": qualifying_periods_completed,
        "missing_periods": missing_periods,
        "approved_exceptions_count": approved_exceptions_count,
        "compliance_percentage": decimal.Decimal(str(compliance_percentage)),
        "qualifying_submission_ids": qualifying_submission_ids,
        "cadence": cadence,
        "formula_explanation": (
            f"{qualifying_periods_completed} qualifying periods ÷ "
            f"({required_periods} required - {approved_exceptions_count} approved exceptions) "
            f"= {compliance_percentage}%"
        ),
    }


def calculate_task_completion(
    *,
    personnel: User,
    project: Project,
) -> Dict[str, Any]:
    """
    Computes task execution metrics for personnel in a project:
    Formula: (Tasks Accepted as Complete / Total Tasks Due) * 100
    """
    tasks_qs = Task.objects.filter(
        project=project,
        assignments__assignee=personnel,
    ).distinct()

    tasks_due = tasks_qs.count()
    tasks_accepted = tasks_qs.filter(status=TaskStatus.COMPLETED).count()
    tasks_blocked = tasks_qs.filter(status=TaskStatus.BLOCKED).count()
    tasks_overdue = tasks_qs.filter(
        Q(status=TaskStatus.OVERDUE)
        | (Q(status__in=[TaskStatus.PENDING, TaskStatus.IN_PROGRESS]) & Q(due_date__lt=timezone.now()))
    ).count()

    completion_pct = 100.0 if tasks_due == 0 else round((tasks_accepted / tasks_due) * 100, 2)

    return {
        "tasks_due": tasks_due,
        "tasks_accepted": tasks_accepted,
        "tasks_blocked": tasks_blocked,
        "tasks_overdue": tasks_overdue,
        "task_completion_percentage": decimal.Decimal(str(completion_pct)),
        "formula_explanation": f"{tasks_accepted} tasks accepted ÷ {tasks_due} tasks due = {completion_pct}%",
    }


def evaluate_threshold_status(
    compliance_percent: decimal.Decimal,
    threshold_percent: decimal.Decimal,
) -> str:
    """Evaluates whether compliance meets or falls below policy threshold."""
    if compliance_percent >= threshold_percent:
        return ThresholdStatus.MEETS_THRESHOLD
    return ThresholdStatus.BELOW_THRESHOLD


@transaction.atomic
def compute_and_persist_summary(
    *,
    organization,
    project: Project,
    personnel: User,
    period: str,
    period_type: str = "weekly",
    policy: Optional[ReportingPolicy] = None,
    reviewer_notes: str = "",
) -> PerformanceSummary:
    """
    Calculates and saves or updates the canonical PerformanceSummary record.
    """
    if policy is None:
        policy = get_or_create_default_policy(organization)

    rep_metrics = calculate_reporting_compliance(
        personnel=personnel,
        project=project,
        period=period,
        policy=policy,
    )
    task_metrics = calculate_task_completion(
        personnel=personnel,
        project=project,
    )

    threshold_status = evaluate_threshold_status(
        compliance_percent=rep_metrics["compliance_percentage"],
        threshold_percent=policy.compliance_threshold_percent,
    )

    existing = PerformanceSummary.objects.filter(
        organization=organization,
        project=project,
        personnel=personnel,
        period=period,
    ).first()
    notes = reviewer_notes if reviewer_notes else (existing.reviewer_notes if existing else "")

    summary, created = PerformanceSummary.objects.update_or_create(
        organization=organization,
        project=project,
        personnel=personnel,
        period=period,
        defaults={
            "period_type": period_type,
            "reporting_cadence": rep_metrics["cadence"],
            "required_periods": rep_metrics["required_periods"],
            "qualifying_periods_completed": rep_metrics["qualifying_periods_completed"],
            "missing_periods": rep_metrics["missing_periods"],
            "approved_exceptions_count": rep_metrics["approved_exceptions_count"],
            "compliance_percentage": rep_metrics["compliance_percentage"],
            "qualifying_submission_ids": rep_metrics["qualifying_submission_ids"],
            "tasks_due": task_metrics["tasks_due"],
            "tasks_accepted": task_metrics["tasks_accepted"],
            "tasks_blocked": task_metrics["tasks_blocked"],
            "tasks_overdue": task_metrics["tasks_overdue"],
            "task_completion_percentage": task_metrics["task_completion_percentage"],
            "threshold_percent": policy.compliance_threshold_percent,
            "threshold_status": threshold_status,
            "policy_version": policy.version,
            "reviewer_notes": notes,
            "last_calculated_at": timezone.now(),
        },
    )

    return summary


@transaction.atomic
def record_performance_exception(
    *,
    organization,
    project: Project,
    personnel: User,
    period: str,
    exception_type: str,
    reason: str,
    excluded_periods_count: int,
    approved_by: User,
    supporting_evidence_ref: str = "",
) -> PerformanceException:
    """
    Records an audited exception override, recalculates the affected summary, and logs audit trail.
    """
    exc = PerformanceException.objects.create(
        organization=organization,
        project=project,
        personnel=personnel,
        period=period,
        exception_type=exception_type,
        reason=reason,
        excluded_periods_count=excluded_periods_count,
        approved_by=approved_by,
        approved_at=timezone.now(),
        supporting_evidence_ref=supporting_evidence_ref,
    )

    compute_and_persist_summary(
        organization=organization,
        project=project,
        personnel=personnel,
        period=period,
    )

    record_audit_event(
        action="performance.exception_recorded",
        target_type="PerformanceException",
        target_id=str(exc.id),
        actor=approved_by,
        organization=organization,
        project=project,
        metadata={
            "personnel_email": personnel.email,
            "period": period,
            "exception_type": exception_type,
            "excluded_periods": excluded_periods_count,
        },
    )

    return exc


def get_performance_overview_stats(organization, project_id: Optional[str] = None) -> Dict[str, Any]:
    """Generates aggregate telemetry metrics across projects."""
    qs = PerformanceSummary.objects.filter(organization=organization)
    if project_id and project_id != "all":
        qs = qs.filter(project_id=project_id)

    total_assessed = qs.values("personnel").distinct().count()
    meeting_threshold = qs.filter(threshold_status=ThresholdStatus.MEETS_THRESHOLD).count()
    avg_compliance = qs.aggregate(avg=Avg("compliance_percentage"))["avg"] or 0.0
    avg_task_completion = qs.aggregate(avg=Avg("task_completion_percentage"))["avg"] or 0.0

    return {
        "totalAssessed": total_assessed,
        "meetingThresholdCount": meeting_threshold,
        "avgReportingCompliance": round(float(avg_compliance), 1),
        "avgTaskCompletion": round(float(avg_task_completion), 1),
    }
