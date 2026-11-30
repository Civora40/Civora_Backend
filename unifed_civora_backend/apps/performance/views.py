"""
Views for Field Performance, Compliance Policies, and Exceptions (Phase 7).
"""
import decimal
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.views import APIView
from apps.access_control.models import SystemRoleSlug
from apps.access_control.permissions import IsTenantMember
from apps.audit.services import record_audit_event
from apps.projects.models import Project
from apps.projects.selectors import get_authorized_projects_for_user
from apps.users.models import User
from common.responses import api_success
from .models import (
    ExceptionType,
    PerformanceException,
    PerformanceSummary,
    ReportingPolicy,
    ThresholdStatus,
)
from .serializers import (
    PerformanceExceptionSerializer,
    ReportingPolicySerializer,
    serialize_performance_assessment,
)
from .services import (
    compute_and_persist_summary,
    get_or_create_default_policy,
    get_performance_overview_stats,
    record_performance_exception,
)


class PerformanceAssessmentsListView(APIView):
    """GET /api/v1/performance/assessments/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Performance"], summary="List field performance assessments")
    def get(self, request):
        org = request.organization
        is_stakeholder = False
        if not request.user.is_platform_admin:
            membership = getattr(request, "organization_membership", None)
            if membership and membership.role.slug == SystemRoleSlug.READ_ONLY_STAKEHOLDER:
                is_stakeholder = True

        authorized_projects = get_authorized_projects_for_user(user=request.user, organization_id=org.id)

        project_id = request.query_params.get("projectId")
        if project_id and project_id != "all":
            projects = authorized_projects.filter(id=project_id)
        else:
            projects = authorized_projects

        period = request.query_params.get("period") or f"Week {timezone.now().isocalendar()[1]} ({timezone.now().strftime('%b %d, %Y')})"

        # Ensure performance summaries exist for personnel in authorized projects
        policy = get_or_create_default_policy(org)
        for proj in projects:
            personnel_users = User.objects.filter(
                organization_memberships__organization=org,
                organization_memberships__is_active=True,
            ).distinct()
            for p in personnel_users:
                compute_and_persist_summary(
                    organization=org,
                    project=proj,
                    personnel=p,
                    period=period,
                    policy=policy,
                )

        summaries_qs = PerformanceSummary.objects.filter(
            organization=org,
            project__in=projects,
        ).select_related("personnel", "project")

        personnel_id = request.query_params.get("personnelId")
        if personnel_id:
            summaries_qs = summaries_qs.filter(personnel_id=personnel_id)

        assessments = [
            serialize_performance_assessment(s, is_stakeholder=is_stakeholder)
            for s in summaries_qs
        ]

        exceptions_qs = PerformanceException.objects.filter(
            project__in=projects
        ).select_related("personnel", "approved_by")

        return api_success(
            data={
                "assessments": assessments,
                "exceptions": PerformanceExceptionSerializer(exceptions_qs, many=True).data,
                "policy": ReportingPolicySerializer(policy).data,
            }
        )


class ReportingPolicyView(APIView):
    """GET, PATCH /api/v1/performance/policy/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Performance"], summary="Get active organizational reporting policy")
    def get(self, request):
        policy = get_or_create_default_policy(request.organization)
        return api_success(data=ReportingPolicySerializer(policy).data)

    @extend_schema(tags=["Performance"], summary="Update organizational compliance threshold or policy")
    def patch(self, request, *args, **kwargs):
        if not request.user.is_platform_admin:
            membership = getattr(request, "organization_membership", None)
            if membership and membership.role.slug in [
                SystemRoleSlug.READ_ONLY_STAKEHOLDER,
                SystemRoleSlug.PROJECT_ENGINEER,
            ]:
                raise PermissionDenied("Insufficient permissions to modify organizational performance policy.")

        policy = get_or_create_default_policy(request.organization)
        body = request.data or {}

        if "complianceThresholdPercent" in body:
            try:
                thresh = decimal.Decimal(str(body["complianceThresholdPercent"]))
                if 0.0 <= thresh <= 100.0:
                    policy.compliance_threshold_percent = thresh
            except Exception:
                raise ValidationError({"complianceThresholdPercent": ["Must be a valid decimal between 0 and 100."]})

        if "cadenceByRole" in body and isinstance(body["cadenceByRole"], dict):
            policy.cadence_by_role = body["cadenceByRole"]

        if "name" in body:
            policy.name = body["name"]

        policy.version = f"v2.{int(timezone.now().timestamp()) % 100}-Audited-by-{request.user.first_name or 'Admin'}"
        policy.effective_date = timezone.now().date()
        policy.save()

        record_audit_event(
            action="performance.policy_updated",
            target_type="ReportingPolicy",
            target_id=str(policy.id),
            actor=request.user,
            organization=request.organization,
            metadata={"new_threshold": str(policy.compliance_threshold_percent), "version": policy.version},
        )

        return api_success(
            data=ReportingPolicySerializer(policy).data,
            message="Reporting policy updated successfully.",
        )


class PerformanceExceptionsView(APIView):
    """GET, POST /api/v1/performance/exceptions/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Performance"], summary="List audited performance exceptions")
    def get(self, request):
        org = request.organization
        authorized_projects = get_authorized_projects_for_user(user=request.user, organization_id=org.id)
        qs = PerformanceException.objects.filter(
            project__in=authorized_projects
        ).select_related("personnel", "approved_by")

        project_id = request.query_params.get("projectId")
        if project_id and project_id != "all":
            qs = qs.filter(project_id=project_id)

        return api_success(data=PerformanceExceptionSerializer(qs, many=True).data)

    @extend_schema(tags=["Performance"], summary="Record an audited performance override / exception")
    def post(self, request):
        if not request.user.is_platform_admin:
            membership = getattr(request, "organization_membership", None)
            if membership and membership.role.slug == SystemRoleSlug.READ_ONLY_STAKEHOLDER:
                raise PermissionDenied("Read-only stakeholders cannot record performance adjustments.")

        body = request.data or {}
        personnel_id = body.get("personnelId")
        period = body.get("period")
        exc_type = body.get("type") or ExceptionType.APPROVED_LEAVE
        reason = body.get("reason")
        excluded_periods = int(body.get("excludedPeriodsCount", 1))
        evidence_ref = body.get("supportingEvidenceRef", "")

        if not personnel_id or not period or not reason:
            raise ValidationError(
                {"error": ["personnelId, period, and reason are required fields."]}
            )

        personnel = get_object_or_404(User, id=personnel_id)
        authorized_projects = get_authorized_projects_for_user(
            user=request.user, organization_id=request.organization.id
        )

        project_id = body.get("projectId")
        project = (
            authorized_projects.filter(id=project_id).first()
            if project_id
            else authorized_projects.first()
        )
        if not project:
            raise ValidationError({"projectId": ["A valid authorized project is required."]})

        exc = record_performance_exception(
            organization=request.organization,
            project=project,
            personnel=personnel,
            period=period,
            exception_type=exc_type,
            reason=reason,
            excluded_periods_count=excluded_periods,
            approved_by=request.user,
            supporting_evidence_ref=evidence_ref,
        )

        # Retrieve updated summary
        summary = PerformanceSummary.objects.filter(
            project=project,
            personnel=personnel,
            period=period,
        ).first()

        assessment_data = (
            serialize_performance_assessment(summary, is_stakeholder=False)
            if summary
            else None
        )

        return api_success(
            data={
                "exception": PerformanceExceptionSerializer(exc).data,
                "updatedAssessment": assessment_data,
            },
            message=f"Performance adjustment recorded for {personnel.full_name} and score updated.",
            status_code=status.HTTP_201_CREATED,
        )


class PerformanceOverviewSummaryView(APIView):
    """GET /api/v1/performance/summary/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Performance"], summary="Get aggregated performance statistics")
    def get(self, request):
        project_id = request.query_params.get("projectId")
        stats = get_performance_overview_stats(
            organization=request.organization,
            project_id=project_id,
        )
        return api_success(data=stats)
