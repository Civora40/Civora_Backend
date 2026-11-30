"""
Phase 7 Security & Integration Test Suite: Task Management & Field Performance.
Validates:
  1. Task creation & deterministic code generation (TSK-<code>-XXXX).
  2. Multi-role assignment (owner, collaborator, verifier).
  3. Evidence attachment & status transition to 'submitted_for_verification'.
  4. Non-negotiable completion rule: Tasks requiring evidence cannot be signed off without verified evidence.
  5. Formal engineering sign-off with acceptance notes and audit trail.
  6. Automated overdue-task detection (due_date < now transitions pending/in_progress to overdue).
  7. Mathematical reporting compliance scoring with anti-gaming flood prevention.
  8. Audited performance exception overrides reducing denominator with auto-recalculation.
  9. Configurable compliance policy threshold updates (75% - 80%).
  10. Stakeholder privacy shield: Read-only stakeholders have reviewer notes masked.
  11. Statutory payroll decoupling notice verified on all policy outputs.
  12. Complete REST API endpoints verification.
"""
import decimal
import json
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.access_control.models import SystemRoleSlug
from apps.access_control.services import seed_canonical_roles_and_permissions
from apps.evidence.models import AttachmentMediaType, SubmissionAttachment
from apps.organizations.models import Organization, OrganizationMembership
from apps.performance.models import (
    ExceptionType,
    PerformanceException,
    PerformanceSummary,
    ReportingCadence,
    ReportingPolicy,
    ThresholdStatus,
)
from apps.performance.services import (
    calculate_reporting_compliance,
    calculate_task_completion,
    compute_and_persist_summary,
    get_or_create_default_policy,
    record_performance_exception,
)
from apps.projects.models import (
    Project,
    ProjectApprovalStatus,
    ProjectDepartment,
    ProjectMembership,
    ProjectStatus,
)
from apps.submissions.models import Submission, SubmissionChannel, SubmissionStatus
from apps.tasks.models import (
    Task,
    TaskAssignment,
    TaskCompletionEvidence,
    TaskPriority,
    TaskStatus,
)
from apps.tasks.services import (
    assign_task,
    attach_task_completion_evidence,
    complete_task_with_signoff,
    create_task,
    detect_and_update_overdue_tasks,
)
from apps.users.models import User


class Phase7TaskAndFieldPerformanceTests(TestCase):
    def setUp(self):
        self.roles = seed_canonical_roles_and_permissions()

        # Create Organization
        self.org = Organization.objects.create(
            name="Civora Engineering Contractors Ltd",
            slug="civora-eng",
        )

        # Users
        self.admin_user = User.objects.create_user(
            email="platform.admin@civora.ng",
            password="SecureAdminPassword123!",
            first_name="Platform",
            last_name="Admin",
            full_name="Platform Admin",
            is_platform_admin=True,
            is_email_verified=True,
        )

        self.pm_user = User.objects.create_user(
            email="project.manager@civora.ng",
            password="SecurePMPassword123!",
            first_name="Folake",
            last_name="Adeyemi",
            full_name="Folake Adeyemi",
            job_title="Resident Project Engineer",
            is_email_verified=True,
        )
        OrganizationMembership.objects.create(
            user=self.pm_user,
            organization=self.org,
            role=self.roles[SystemRoleSlug.ORGANIZATION_ADMIN],
            is_active=True,
        )

        self.engineer_user = User.objects.create_user(
            email="site.engineer@civora.ng",
            password="SecureEngineerPassword123!",
            first_name="Tunde",
            last_name="Bakare",
            full_name="Tunde Bakare",
            job_title="Project Engineer",
            is_email_verified=True,
        )
        OrganizationMembership.objects.create(
            user=self.engineer_user,
            organization=self.org,
            role=self.roles[SystemRoleSlug.PROJECT_ENGINEER],
            is_active=True,
        )

        self.stakeholder_user = User.objects.create_user(
            email="auditor@ministry-of-works.gov.ng",
            password="SecureStakeholderPassword123!",
            first_name="Ministry",
            last_name="Inspector",
            full_name="Ministry Inspector",
            job_title="External Compliance Auditor",
            is_email_verified=True,
        )
        OrganizationMembership.objects.create(
            user=self.stakeholder_user,
            organization=self.org,
            role=self.roles[SystemRoleSlug.READ_ONLY_STAKEHOLDER],
            is_active=True,
        )

        # Active Approved Project
        self.project = Project.objects.create(
            organization=self.org,
            name="Lekki Coastal Expressway Phase 2",
            code="LCE-02",
            status=ProjectStatus.ACTIVE,
            approval_status=ProjectApprovalStatus.APPROVED,
            reviewed_by=self.admin_user,
            reviewed_at=timezone.now(),
            lead_engineer_name=self.pm_user.full_name,
        )
        ProjectMembership.objects.create(
            organization=self.org,
            project=self.project,
            user=self.pm_user,
            role=self.roles[SystemRoleSlug.ORGANIZATION_ADMIN],
            is_active=True,
        )
        ProjectMembership.objects.create(
            organization=self.org,
            project=self.project,
            user=self.engineer_user,
            role=self.roles[SystemRoleSlug.PROJECT_ENGINEER],
            is_active=True,
        )
        ProjectMembership.objects.create(
            organization=self.org,
            project=self.project,
            user=self.stakeholder_user,
            role=self.roles[SystemRoleSlug.READ_ONLY_STAKEHOLDER],
            is_active=True,
        )

        self.department = ProjectDepartment.objects.create(
            organization=self.org,
            project=self.project,
            name="Structural Concrete",
            code="STR-01",
        )

        # Initialize Default Policy
        self.policy = get_or_create_default_policy(self.org)

        # API Clients
        self.pm_client = APIClient()
        self.pm_client.force_authenticate(user=self.pm_user)
        self.pm_client.defaults["HTTP_X_ORGANIZATION_ID"] = str(self.org.id)

        self.engineer_client = APIClient()
        self.engineer_client.force_authenticate(user=self.engineer_user)
        self.engineer_client.defaults["HTTP_X_ORGANIZATION_ID"] = str(self.org.id)

        self.stakeholder_client = APIClient()
        self.stakeholder_client.force_authenticate(user=self.stakeholder_user)
        self.stakeholder_client.defaults["HTTP_X_ORGANIZATION_ID"] = str(self.org.id)

    def test_01_task_creation_and_code_generation(self):
        """Test task creation, deterministic code format, and assignment."""
        task = create_task(
            organization=self.org,
            project=self.project,
            title="Inspect Pier 14 Rebar Reinforcement",
            description="Check rebar spacing against BS 8110 specifications.",
            created_by=self.pm_user,
            priority=TaskPriority.HIGH,
            assigned_user=self.engineer_user,
            role_in_task="owner",
        )

        self.assertEqual(task.code, "TSK-LCE-02-0001")
        self.assertEqual(task.status, TaskStatus.PENDING)
        self.assertEqual(task.priority, TaskPriority.HIGH)
        self.assertTrue(task.requires_evidence)

        # Verify assignment
        assignment = task.assignments.first()
        self.assertIsNotNone(assignment)
        self.assertEqual(assignment.assignee, self.engineer_user)
        self.assertEqual(assignment.role_in_task, "owner")

    def test_02_task_delegation_assignment(self):
        """Test assigning collaborators and verifiers to an existing task."""
        task = create_task(
            organization=self.org,
            project=self.project,
            title="Slump Test Batch B-42",
            created_by=self.pm_user,
        )

        assignment = assign_task(
            task=task,
            assignee=self.engineer_user,
            assigned_by=self.pm_user,
            role_in_task="collaborator",
        )

        self.assertEqual(assignment.role_in_task, "collaborator")
        self.assertEqual(assignment.assignee, self.engineer_user)

    def test_03_task_evidence_linking(self):
        """Test linking field submission as completion evidence triggers status transition."""
        task = create_task(
            organization=self.org,
            project=self.project,
            title="Cube Crushing 7-Day Test",
            created_by=self.pm_user,
            assigned_user=self.engineer_user,
        )

        sub = Submission.objects.create(
            organization=self.org,
            project=self.project,
            reference_code="SUB-LCE02-0001",
            title="Cube Crushing 7-Day Test Result",
            raw_text="Cube test result: 32.5 N/mm2 achieved for Pier 14",
            channel=SubmissionChannel.TELEGRAM,
            submitted_by=self.engineer_user,
            status=SubmissionStatus.PENDING_REVIEW,
        )

        evidence = attach_task_completion_evidence(
            task=task,
            submitted_by=self.engineer_user,
            submission=sub,
            notes="Attached telegram laboratory test slip.",
        )

        task.refresh_from_db()
        self.assertEqual(task.status, TaskStatus.SUBMITTED_FOR_VERIFICATION)
        self.assertFalse(evidence.is_accepted)
        self.assertEqual(evidence.task, task)
        self.assertEqual(evidence.submission, sub)

    def test_04_task_completion_requires_evidence_gate(self):
        """A task with requires_evidence=True cannot be completed without attached evidence."""
        task = create_task(
            organization=self.org,
            project=self.project,
            title="Critical Structural Inspection Pier 14",
            created_by=self.pm_user,
            requires_evidence=True,
        )

        # Attempting sign-off without evidence fails
        res = self.pm_client.post(
            f"/api/v1/tasks/{task.id}/complete/",
            data={"acceptanceNotes": "Looks good from office"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("requires completion evidence", str(res.data))

        # Attach evidence
        sub = Submission.objects.create(
            organization=self.org,
            project=self.project,
            reference_code="SUB-LCE02-0002",
            title="Rebar inspection report photo",
            raw_text="Rebar inspection report photo attached",
            submitted_by=self.engineer_user,
        )
        attach_task_completion_evidence(
            task=task,
            submitted_by=self.engineer_user,
            submission=sub,
            notes="Field observation photo confirmed.",
        )

        # Now formal sign-off succeeds
        res_ok = self.pm_client.post(
            f"/api/v1/tasks/{task.id}/complete/",
            data={"acceptanceNotes": "Engineering sign-off confirmed by Lead Structural Engineer."},
            format="json",
        )
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)
        task.refresh_from_db()
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(task.verified_by, self.pm_user)
        self.assertIn("Engineering sign-off confirmed", task.acceptance_notes)
        self.assertTrue(task.completion_evidence.first().is_accepted)

    def test_05_overdue_task_detection(self):
        """Tasks with due_date in past are flagged as overdue."""
        past_due = timezone.now() - timezone.timedelta(days=2)
        task = Task.objects.create(
            organization=self.org,
            project=self.project,
            code="TSK-LCE-02-OVERDUE",
            title="Overdue Drainage Sump Cleaning",
            status=TaskStatus.IN_PROGRESS,
            due_date=past_due,
            created_by=self.pm_user,
        )

        updated_count = detect_and_update_overdue_tasks(self.project)
        self.assertGreaterEqual(updated_count, 1)

        task.refresh_from_db()
        self.assertEqual(task.status, TaskStatus.OVERDUE)

    def test_06_reporting_compliance_and_flood_prevention(self):
        """
        Tests calculation of reporting compliance %:
        - 6 required periods for daily cadence
        - Anti-gaming: 3 submissions on the same calendar day count as 1 qualifying slot
        """
        now = timezone.now()
        # Create 3 submissions on Day 1
        for i in range(3):
            Submission.objects.create(
                organization=self.org,
                project=self.project,
                reference_code=f"SUB-D1-{i}",
                title=f"Progress report update {i}",
                raw_text=f"Progress report update {i}",
                submitted_by=self.engineer_user,
                status=SubmissionStatus.PENDING_REVIEW,
                created_at=now,
            )

        # Create 1 submission on Day 2
        sub_d2 = Submission.objects.create(
            organization=self.org,
            project=self.project,
            reference_code="SUB-D2-0",
            title="Progress report day 2",
            raw_text="Progress report day 2",
            submitted_by=self.engineer_user,
            status=SubmissionStatus.PENDING_REVIEW,
        )
        Submission.objects.filter(id=sub_d2.id).update(created_at=now - timezone.timedelta(days=1))

        period = "Week 48 (Nov 24 - Nov 30, 2026)"
        metrics = calculate_reporting_compliance(
            personnel=self.engineer_user,
            project=self.project,
            period=period,
            policy=self.policy,
        )

        # Required: 6 (Daily)
        # Completed unique slots: 2 (Day 1 + Day 2) despite 4 submissions!
        self.assertEqual(metrics["required_periods"], 6)
        self.assertEqual(metrics["qualifying_periods_completed"], 2)
        # Expected compliance = (2 / 6) * 100 = 33.33%
        self.assertEqual(metrics["compliance_percentage"], decimal.Decimal("33.33"))

    def test_07_audited_performance_exception_override(self):
        """
        Test recording an approved leave exception:
        - Reduces denominator from 6 to 4 (6 - 2 excluded slots)
        - Increases compliance % from (2/6 = 33.33%) to (2/4 = 50.00%)
        """
        period = "Week 48 (Nov 24 - Nov 30, 2026)"

        # Record 2 submissions across 2 distinct days
        now = timezone.now()
        Submission.objects.create(
            organization=self.org,
            project=self.project,
            reference_code="SUB-EXC-01",
            title="Day 1 update",
            raw_text="Day 1 update",
            submitted_by=self.engineer_user,
            created_at=now,
        )
        sub_exc2 = Submission.objects.create(
            organization=self.org,
            project=self.project,
            reference_code="SUB-EXC-02",
            title="Day 2 update",
            raw_text="Day 2 update",
            submitted_by=self.engineer_user,
        )
        Submission.objects.filter(id=sub_exc2.id).update(created_at=now - timezone.timedelta(days=1))

        # Record audited medical leave exception for 2 days
        exc = record_performance_exception(
            organization=self.org,
            project=self.project,
            personnel=self.engineer_user,
            period=period,
            exception_type=ExceptionType.APPROVED_LEAVE,
            reason="Approved medical quarantine following malaria treatment.",
            excluded_periods_count=2,
            approved_by=self.pm_user,
            supporting_evidence_ref="LEAVE-MED-2026-042",
        )

        self.assertEqual(exc.excluded_periods_count, 2)
        self.assertEqual(exc.approved_by, self.pm_user)

        # Verify summary was recalculated
        summary = PerformanceSummary.objects.get(
            project=self.project,
            personnel=self.engineer_user,
            period=period,
        )
        self.assertEqual(summary.approved_exceptions_count, 2)
        self.assertEqual(summary.qualifying_periods_completed, 2)
        # (2 / (6 - 2)) * 100 = (2 / 4) * 100 = 50.00%
        self.assertEqual(summary.compliance_percentage, decimal.Decimal("50.00"))

    def test_08_policy_threshold_adjustment_and_rbac(self):
        """
        Tests updating compliance threshold from 80% to 75%:
        - PM / Admin can update
        - Read-only stakeholder is blocked with HTTP 403
        """
        # PM updates threshold to 75%
        res = self.pm_client.patch(
            "/api/v1/performance/policy/",
            data={"complianceThresholdPercent": 75.0},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["data"]["complianceThresholdPercent"], 75.0)

        # Stakeholder attempting update gets 403
        res_denied = self.stakeholder_client.patch(
            "/api/v1/performance/policy/",
            data={"complianceThresholdPercent": 60.0},
            format="json",
        )
        self.assertEqual(res_denied.status_code, status.HTTP_403_FORBIDDEN)

    def test_09_stakeholder_privacy_masking(self):
        """Read-only stakeholders can see compliance %, but reviewerNotes are masked to None."""
        period = "Week 48 (Nov 24 - Nov 30, 2026)"
        compute_and_persist_summary(
            organization=self.org,
            project=self.project,
            personnel=self.engineer_user,
            period=period,
            reviewer_notes="Private internal note: Engineer has minor latency in submitting slump sheets.",
        )

        # PM sees notes
        pm_res = self.pm_client.get(f"/api/v1/performance/assessments/?period={period}")
        self.assertEqual(pm_res.status_code, status.HTTP_200_OK)
        assessments_pm = pm_res.data["data"]["assessments"]
        eng_assessment_pm = next((a for a in assessments_pm if a["personnelId"] == str(self.engineer_user.id)), None)
        self.assertIsNotNone(eng_assessment_pm)
        self.assertIn("Private internal note", eng_assessment_pm["reviewerNotes"])

        # Stakeholder has reviewerNotes masked to None
        stk_res = self.stakeholder_client.get(f"/api/v1/performance/assessments/?period={period}")
        self.assertEqual(stk_res.status_code, status.HTTP_200_OK)
        assessments_stk = stk_res.data["data"]["assessments"]
        eng_assessment_stk = next((a for a in assessments_stk if a["personnelId"] == str(self.engineer_user.id)), None)
        self.assertIsNotNone(eng_assessment_stk)
        self.assertIsNone(eng_assessment_stk["reviewerNotes"])

    def test_10_statutory_payroll_decoupling_notice(self):
        """Statutory notice decoupling compliance scores from automated salary deductions is present."""
        res = self.pm_client.get("/api/v1/performance/policy/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        notice = res.data["data"]["payrollDecoupledNotice"]
        self.assertIn("Nigerian Labour Act", notice)
        self.assertIn("strictly decoupled from", notice)
        self.assertIn("automated site staff salary withholding", notice)

    def test_11_rest_api_exceptions_workflow(self):
        """End-to-end REST API test: record an exception via POST /performance/exceptions/."""
        period = "Week 48 (Nov 24 - Nov 30, 2026)"
        post_data = {
            "personnelId": str(self.engineer_user.id),
            "projectId": str(self.project.id),
            "period": period,
            "type": "weather_delay",
            "reason": "Severe tropical rainstorm caused site flooding and safety shutdown.",
            "excludedPeriodsCount": 1,
            "supportingEvidenceRef": "MET-LOG-LAG-20261128",
        }
        res = self.pm_client.post("/api/v1/performance/exceptions/", data=post_data, format="json")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["data"]["exception"]["type"], "weather_delay")
        self.assertIsNotNone(res.data["data"]["updatedAssessment"])

    def test_12_rest_api_summary_overview(self):
        """Telemetry summary endpoint returns valid aggregated statistics."""
        res = self.pm_client.get("/api/v1/performance/summary/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("totalAssessed", res.data["data"])
        self.assertIn("meetingThresholdCount", res.data["data"])
        self.assertIn("avgReportingCompliance", res.data["data"])
        self.assertIn("avgTaskCompletion", res.data["data"])
