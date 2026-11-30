"""
Models for Field Performance, Reporting Compliance, and Policy Governance (Phase 7).
Enforces statutory decoupling from payroll and audited exception overrides.
"""
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from common.models import ProjectScopedModel, TenantScopedModel


class ExceptionType(models.TextChoices):
    APPROVED_LEAVE = "approved_leave", "Approved Leave"
    SITE_CLOSURE = "site_closure", "Site Closure"
    REASSIGNED_DUTY = "reassigned_duty", "Reassigned Duty"
    WEATHER_DELAY = "weather_delay", "Weather Delay"
    DATA_CORRECTION = "data_correction", "Data Correction"
    OTHER = "other_approved_reason", "Other Approved Reason"


class ThresholdStatus(models.TextChoices):
    MEETS_THRESHOLD = "meets_threshold", "Meets Threshold"
    BELOW_THRESHOLD = "below_threshold", "Below Threshold"
    PENDING_REVIEW = "pending_review", "Pending Review"


class ReportingCadence(models.TextChoices):
    DAILY = "daily", "Daily (6-day construction week)"
    TWICE_WEEKLY = "twice_weekly", "Twice Weekly"
    WEEKLY = "weekly", "Weekly"
    BIWEEKLY = "biweekly", "Bi-Weekly"


class ReportingPolicy(TenantScopedModel):
    """
    Configurable organizational reporting compliance threshold & policy rules.
    Statutorily decoupled from automated payroll deductions.
    """

    name = models.CharField(max_length=255, default="Standard Field Reporting & Governance Policy")
    compliance_threshold_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=80.00,
        validators=[MinValueValidator(0.0), MaxValueValidator(100.0)],
        help_text="Configurable target compliance percentage (typically 75.0% or 80.0%).",
    )
    cadence_by_role = models.JSONField(
        default=dict,
        blank=True,
        help_text="Mapping of user professional title / role to required reporting cadence.",
    )
    approved_exception_types = models.JSONField(
        default=list,
        blank=True,
        help_text="List of permitted exception types eligible for denominator exclusion.",
    )
    version = models.CharField(max_length=60, default="v2.4-Audited")
    effective_date = models.DateField(default=timezone.now)
    is_active = models.BooleanField(default=True)
    is_client_proposed_guideline = models.BooleanField(
        default=True,
        help_text="Flag indicating advisory guideline pending formal collective bargaining / project agreement.",
    )
    payroll_decoupled_notice = models.TextField(
        default=(
            "Statutory Notice: Submittal compliance percentages represent technical quality "
            "indicators for project monitoring only. In accordance with Nigerian Labour Act guidelines "
            "and the Civora Governance Charter, they are strictly decoupled from and shall not be used "
            "for automated site staff salary withholding or disciplinary payroll deductions."
        )
    )

    class Meta:
        db_table = "civora_reporting_policies"
        ordering = ["-effective_date", "-created_at"]

    def __str__(self) -> str:
        return f"{self.name} ({self.version}) - {self.compliance_threshold_percent}%"


class PerformanceException(ProjectScopedModel):
    """
    Audited override record that reduces eligible reporting denominator for authorized reasons.
    """

    personnel = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="performance_exceptions",
    )
    period = models.CharField(max_length=100, db_index=True, help_text="e.g. 2026-W48 or October 2026")
    exception_type = models.CharField(
        max_length=60,
        choices=ExceptionType.choices,
        default=ExceptionType.APPROVED_LEAVE,
    )
    reason = models.TextField(help_text="Statutory or operational justification for adjustment.")
    excluded_periods_count = models.PositiveIntegerField(
        default=1,
        help_text="Number of required submittal periods excluded from the compliance denominator.",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_performance_exceptions",
    )
    approved_at = models.DateTimeField(default=timezone.now)
    supporting_evidence_ref = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        db_table = "civora_performance_exceptions"
        ordering = ["-approved_at"]
        indexes = [
            models.Index(fields=["project", "personnel", "period"], name="idx_perf_exc_user_period"),
        ]

    def __str__(self) -> str:
        return f"Exception for {self.personnel.email} ({self.period}: -{self.excluded_periods_count} slots)"


class PerformanceSummary(ProjectScopedModel):
    """
    Persisted weekly or monthly field performance calculation for personnel on a Project.
    """

    personnel = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="performance_summaries",
    )
    period = models.CharField(max_length=100, db_index=True)
    period_type = models.CharField(max_length=20, default="weekly")
    reporting_cadence = models.CharField(max_length=30, default=ReportingCadence.DAILY)

    # Reporting Metrics
    required_periods = models.PositiveIntegerField(default=6)
    qualifying_periods_completed = models.PositiveIntegerField(default=0)
    missing_periods = models.PositiveIntegerField(default=0)
    approved_exceptions_count = models.PositiveIntegerField(default=0)
    compliance_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    qualifying_submission_ids = models.JSONField(default=list, blank=True)

    # Task Execution Metrics
    tasks_due = models.PositiveIntegerField(default=0)
    tasks_accepted = models.PositiveIntegerField(default=0)
    tasks_blocked = models.PositiveIntegerField(default=0)
    tasks_overdue = models.PositiveIntegerField(default=0)
    task_completion_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)

    # Threshold Status
    threshold_percent = models.DecimalField(max_digits=5, decimal_places=2, default=80.00)
    threshold_status = models.CharField(
        max_length=30,
        choices=ThresholdStatus.choices,
        default=ThresholdStatus.PENDING_REVIEW,
    )
    policy_version = models.CharField(max_length=60, default="v2.4-Audited")
    reviewer_notes = models.TextField(blank=True, default="")
    last_calculated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "civora_performance_summaries"
        ordering = ["-last_calculated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "personnel", "period"],
                name="uq_project_personnel_period_summary",
            )
        ]
        indexes = [
            models.Index(fields=["organization", "project", "period"], name="idx_perf_sum_proj_period"),
            models.Index(fields=["personnel", "period"], name="idx_perf_sum_user_period"),
        ]

    def __str__(self) -> str:
        return f"{self.personnel.email} | {self.period}: {self.compliance_percentage}% ({self.threshold_status})"
