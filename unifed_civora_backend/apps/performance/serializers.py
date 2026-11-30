"""
Serializers for Performance Assessments, Governance Policies, and Exceptions (Phase 7).
"""
from rest_framework import serializers
from .models import PerformanceException, PerformanceSummary, ReportingPolicy


class PerformanceExceptionSerializer(serializers.ModelSerializer):
    personnelId = serializers.UUIDField(source="personnel.id", read_only=True)
    personnelName = serializers.CharField(source="personnel.full_name", read_only=True)
    approvedBy = serializers.CharField(source="approved_by.full_name", read_only=True)
    approvedAt = serializers.DateTimeField(source="approved_at", read_only=True)
    type = serializers.CharField(source="exception_type")
    excludedPeriodsCount = serializers.IntegerField(source="excluded_periods_count")
    supportingEvidenceRef = serializers.CharField(source="supporting_evidence_ref", required=False, allow_blank=True)

    class Meta:
        model = PerformanceException
        fields = [
            "id",
            "personnelId",
            "personnelName",
            "period",
            "type",
            "reason",
            "excludedPeriodsCount",
            "approvedBy",
            "approvedAt",
            "supportingEvidenceRef",
        ]


class ReportingPolicySerializer(serializers.ModelSerializer):
    complianceThresholdPercent = serializers.FloatField(source="compliance_threshold_percent")
    cadenceByRole = serializers.JSONField(source="cadence_by_role")
    approvedExceptionTypes = serializers.JSONField(source="approved_exception_types")
    isClientProposedGuideline = serializers.BooleanField(source="is_client_proposed_guideline")
    payrollDecoupledNotice = serializers.CharField(source="payroll_decoupled_notice")
    effectiveDate = serializers.DateField(source="effective_date")

    class Meta:
        model = ReportingPolicy
        fields = [
            "id",
            "name",
            "effectiveDate",
            "version",
            "complianceThresholdPercent",
            "cadenceByRole",
            "approvedExceptionTypes",
            "isClientProposedGuideline",
            "payrollDecoupledNotice",
        ]


def serialize_performance_assessment(
    summary: PerformanceSummary,
    is_stakeholder: bool = False,
) -> dict:
    """Serializes a PerformanceSummary into the exact PerformanceAssessment frontend format."""
    p = summary.personnel
    proj = summary.project

    exceptions = PerformanceException.objects.filter(
        project=proj,
        personnel=p,
        period=summary.period,
    ).select_related("approved_by")

    data = {
        "id": str(summary.id),
        "personnelId": str(p.id),
        "personnelName": p.full_name,
        "professionalTitle": p.job_title or "Project Engineer",
        "department": (
            proj.departments.first().name if hasattr(proj, "departments") and proj.departments.exists() else "Engineering & Site Ops"
        ),
        "projectId": str(proj.id),
        "projectName": proj.name,
        "period": summary.period,
        "reportingCadence": summary.reporting_cadence,
        "reportingMetrics": {
            "requiredPeriods": summary.required_periods,
            "qualifyingPeriodsCompleted": summary.qualifying_periods_completed,
            "missingPeriods": summary.missing_periods,
            "approvedExceptionsCount": summary.approved_exceptions_count,
            "compliancePercentage": float(summary.compliance_percentage),
            "qualifyingSubmissionIds": summary.qualifying_submission_ids,
        },
        "taskMetrics": {
            "tasksDue": summary.tasks_due,
            "tasksAccepted": summary.tasks_accepted,
            "tasksBlocked": summary.tasks_blocked,
            "tasksOverdue": summary.tasks_overdue,
            "taskCompletionPercentage": float(summary.task_completion_percentage),
        },
        "thresholdConfig": {
            "thresholdPercent": float(summary.threshold_percent),
            "status": summary.threshold_status,
            "policyVersion": summary.policy_version,
        },
        "exceptions": [
            PerformanceExceptionSerializer(exc).data for exc in exceptions
        ],
        "reviewerNotes": None if is_stakeholder else (summary.reviewer_notes or None),
        "lastCalculatedAt": summary.last_calculated_at.isoformat(),
    }
    return data
