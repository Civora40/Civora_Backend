"""
Phase 8 Security & Integration Test Suite: Report Generation & Document Management.
Validates:
  1. Template creation & schema instantiation (ReportTemplate).
  2. Report draft generation with automated code assignment & section instantiation.
  3. Evidence linking & cross-project boundary protection.
  4. Separation of duties enforcement (author cannot self-approve or publish).
  5. Supervising reviewer approval workflow.
  6. Publication, immutable version locking (is_immutable=True), and content snapshotting.
  7. Tamper rejection: in-place edits to released reports are prohibited.
  8. Version bumping (v1.0 -> v2.0) with change summary tracking.
  9. Binary PDF generation with ReportLab (validating %PDF-, headers, footers, watermark, SHA-256).
  10. Binary DOCX generation with python-docx (validating Word document structure).
  11. Cryptographic SHA-256 checksum calculation & verification endpoint.
  12. Stakeholder privacy shield (stakeholders see only released reports, cannot access drafts).
  13. Multi-tenant isolation across organizations.
  14. Audit trail logging for all reporting and document events.
"""
import hashlib
import io
from io import BytesIO
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.access_control.models import SystemRoleSlug
from apps.access_control.services import seed_canonical_roles_and_permissions
from apps.audit.models import AuditLog
from apps.document_management.models import DocumentType, GeneratedDocument
from apps.document_management.renderers.docx_renderer import CivoraDocxRenderer
from apps.document_management.renderers.pdf_renderer import CivoraPdfRenderer
from apps.document_management.services import (
    generate_report_document,
    package_dossier_zip,
    verify_document_integrity,
)
from apps.evidence.models import AttachmentMediaType, SubmissionAttachment
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import (
    Project,
    ProjectApprovalStatus,
    ProjectDepartment,
    ProjectMembership,
    ProjectStatus,
)
from apps.reports.models import (
    Report,
    ReportEvidenceLink,
    ReportSection,
    ReportStatus,
    ReportTemplate,
    ReportType,
    ReportVersion,
)
from apps.reports.services import (
    approve_report,
    auto_populate_evidence_for_period,
    bump_report_version,
    create_report_from_template,
    link_evidence_to_report,
    publish_report,
    request_report_changes,
    submit_report_for_review,
)
from apps.submissions.models import Submission, SubmissionChannel, SubmissionStatus, SubmissionType
from apps.users.models import User


class Phase8ReportGenerationAndDocumentManagementTests(TestCase):
    def setUp(self):
        self.roles = seed_canonical_roles_and_permissions()

        # Primary Tenant Organization
        self.org_a = Organization.objects.create(
            name="Civora Coastal Infrastructure Ltd",
            slug="civora-coastal",
            code="CIV-COASTAL",
        )

        # Secondary Tenant Organization (for multi-tenant boundary checks)
        self.org_b = Organization.objects.create(
            name="Apex Northern Engineering Ltd",
            slug="apex-northern",
            code="APEX-NORTH",
        )

        # Platform Admin
        self.admin_user = User.objects.create_user(
            email="platform.admin@civora.ng",
            password="SecureAdminPassword123!",
            first_name="Platform",
            last_name="Admin",
            full_name="Platform Admin",
            is_platform_admin=True,
            is_email_verified=True,
        )

        # Supervising Reviewer / PM (Org A)
        self.pm_user = User.objects.create_user(
            email="pm.folake@civora.ng",
            password="SecurePMPassword123!",
            first_name="Folake",
            last_name="Adeyemi",
            full_name="Engr. Folake Adeyemi",
            job_title="Resident Supervising Engineer",
            is_email_verified=True,
        )
        OrganizationMembership.objects.create(
            user=self.pm_user,
            organization=self.org_a,
            role=self.roles[SystemRoleSlug.SUPERVISING_REVIEWER],
            is_active=True,
        )

        # Site Engineer / Report Author (Org A)
        self.engineer_user = User.objects.create_user(
            email="engineer.tunde@civora.ng",
            password="SecureEngineerPassword123!",
            first_name="Tunde",
            last_name="Bakare",
            full_name="Tunde Bakare",
            job_title="Lead Site QA Engineer",
            is_email_verified=True,
        )
        OrganizationMembership.objects.create(
            user=self.engineer_user,
            organization=self.org_a,
            role=self.roles[SystemRoleSlug.PROJECT_ENGINEER],
            is_active=True,
        )

        # External Stakeholder (Org A)
        self.stakeholder_user = User.objects.create_user(
            email="stakeholder.dr_okeke@civora.ng",
            password="SecureStakeholderPassword123!",
            first_name="Emeka",
            last_name="Okeke",
            full_name="Dr. Emeka Okeke",
            job_title="Federal Infrastructure Inspector",
            is_email_verified=True,
        )
        OrganizationMembership.objects.create(
            user=self.stakeholder_user,
            organization=self.org_a,
            role=self.roles[SystemRoleSlug.READ_ONLY_STAKEHOLDER],
            is_active=True,
        )

        # User from Org B
        self.org_b_user = User.objects.create_user(
            email="engineer.b@apex.ng",
            password="SecureOrgBPassword123!",
            first_name="Bello",
            last_name="Kano",
            full_name="Bello Kano",
            job_title="Northern Rail Lead",
            is_email_verified=True,
        )
        OrganizationMembership.objects.create(
            user=self.org_b_user,
            organization=self.org_b,
            role=self.roles[SystemRoleSlug.PROJECT_ENGINEER],
            is_active=True,
        )

        # Primary Project in Org A: Lagos-Calabar Coastal Highway
        self.project_a = Project.objects.create(
            organization=self.org_a,
            code="LCR-S2-2026",
            name="Lagos-Calabar Coastal Highway — Section 2",
            lead_engineer_name="Tunde Bakare",
            status=ProjectStatus.ACTIVE,
            approval_status=ProjectApprovalStatus.APPROVED,
        )
        ProjectMembership.objects.create(
            organization=self.org_a,
            project=self.project_a,
            user=self.pm_user,
            role=self.roles[SystemRoleSlug.SUPERVISING_REVIEWER],
            is_active=True,
        )
        ProjectMembership.objects.create(
            organization=self.org_a,
            project=self.project_a,
            user=self.engineer_user,
            role=self.roles[SystemRoleSlug.PROJECT_ENGINEER],
            is_active=True,
        )
        ProjectMembership.objects.create(
            organization=self.org_a,
            project=self.project_a,
            user=self.stakeholder_user,
            role=self.roles[SystemRoleSlug.READ_ONLY_STAKEHOLDER],
            is_active=True,
        )

        # Foreign Project in Org B: Kano-Maradi Rail Corridor
        self.project_b = Project.objects.create(
            organization=self.org_b,
            code="KMR-S1-2026",
            name="Kano-Maradi Rail Corridor — Section 1",
            lead_engineer_name="Bello Kano",
            status=ProjectStatus.ACTIVE,
            approval_status=ProjectApprovalStatus.APPROVED,
        )
        ProjectMembership.objects.create(
            organization=self.org_b,
            project=self.project_b,
            user=self.org_b_user,
            role=self.roles[SystemRoleSlug.PROJECT_ENGINEER],
            is_active=True,
        )

        # Verified Field Submissions in Project A
        self.submission_1 = Submission.objects.create(
            organization=self.org_a,
            project=self.project_a,
            reference_code="SUB-LCR-2611-001",
            title="Chainage 14+200 Concrete Pour Compressive Strength Test",
            submission_type=SubmissionType.QUALITY_INSPECTION,
            status=SubmissionStatus.APPROVED,
            channel=SubmissionChannel.WEB_PORTAL,
            submitted_by=self.engineer_user,
        )
        self.attachment_1 = SubmissionAttachment.objects.create(
            organization=self.org_a,
            project=self.project_a,
            submission=self.submission_1,
            media_type=AttachmentMediaType.DOCUMENT_PDF,
            file_name="slump_and_cube_test_results.pdf",
            storage_key="evidence/slump_and_cube_test_results.pdf",
            file_size_bytes=245000,
            mime_type="application/pdf",
            sha256_checksum="a"*64,
            is_verified=True,
            uploaded_by=self.engineer_user,
        )

        # Submission in Project B (Foreign)
        self.submission_foreign = Submission.objects.create(
            organization=self.org_b,
            project=self.project_b,
            reference_code="SUB-KMR-2611-099",
            title="Kano Earthworks Subgrade Density Test",
            submission_type=SubmissionType.QUALITY_INSPECTION,
            status=SubmissionStatus.APPROVED,
            channel=SubmissionChannel.WEB_PORTAL,
            submitted_by=self.org_b_user,
        )

        self.client = APIClient()

    def test_01_template_creation_and_instantiation(self):
        """Validates ReportTemplate creation and instantiation of an initial report draft."""
        # 1. Create Template via API
        self.client.force_authenticate(user=self.pm_user)
        tpl_payload = {
            "name": "Federal Highway Weekly Engineering Progress Template",
            "code": "TPL-FHW-WPR-01",
            "report_type": ReportType.WEEKLY_PROGRESS,
            "description": "Standardized statutory weekly progress template for federal dual-carriage highways.",
            "defaultSections": [
                {"sectionKey": "exec_summary", "title": "1. Executive Summary", "content": "Summary of works."},
                {"sectionKey": "earthworks", "title": "2. Subgrade Earthworks & Compaction", "content": ""},
                {"sectionKey": "bridge_structures", "title": "3. Bridge Abutments & Pier Pours", "content": ""},
            ],
        }
        res_tpl = self.client.post("/api/v1/reports/templates/", tpl_payload, format="json")
        self.assertEqual(res_tpl.status_code, status.HTTP_201_CREATED)
        tpl_id = res_tpl.data["data"]["id"]

        # 2. Instantiate Report from Template
        self.client.force_authenticate(user=self.engineer_user)
        report_payload = {
            "projectId": str(self.project_a.id),
            "templateId": tpl_id,
            "title": "Lagos-Calabar Coastal Highway — Week 44 Progress Report",
            "reportType": ReportType.WEEKLY_PROGRESS,
            "reportingPeriodStart": "2026-10-25",
            "reportingPeriodEnd": "2026-10-31",
            "executiveSummary": "All pavement stabilization and bridge pier works progressed ahead of schedule.",
        }
        res_rep = self.client.post("/api/v1/reports/", report_payload, format="json")
        self.assertEqual(res_rep.status_code, status.HTTP_201_CREATED)
        rep_data = res_rep.data["data"]

        # Assertions
        self.assertTrue(rep_data["reference_code"].startswith("WPR-LCR-S2-2026-"))
        self.assertEqual(rep_data["status"], "draft")
        self.assertEqual(rep_data["workflowStatus"], "draft")
        self.assertEqual(rep_data["currentVersion"], "v1.0")
        self.assertEqual(len(rep_data["sections"]), 3)
        self.assertEqual(rep_data["sections"][0]["title"], "1. Executive Summary")

    def test_02_field_evidence_linking_and_cross_project_protection(self):
        """Verifies evidence linkage and strict rejection of foreign cross-project citations."""
        report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="LCR Coastal Highway Structural QA/QC Dossier",
        )

        # 1. Valid Evidence Linking (Same Project)
        self.client.force_authenticate(user=self.engineer_user)
        link_payload = {
            "submissionId": str(self.submission_1.id),
            "attachmentId": str(self.attachment_1.id),
            "citationLabel": "EVD-CUBE-01",
            "notes": "Verified 28-day cube crushing strength reached 42.5 MPa.",
        }
        res_link = self.client.post(f"/api/v1/reports/{report.id}/evidence/", link_payload, format="json")
        self.assertEqual(res_link.status_code, status.HTTP_201_CREATED)
        self.assertEqual(report.evidence_links.count(), 1)
        self.assertEqual(report.evidence_links.first().citation_label, "EVD-CUBE-01")

        # 2. Cross-Project Violation Attempt (Linking Submission from Project B to Report in Project A)
        invalid_payload = {
            "submissionId": str(self.submission_foreign.id),
            "citationLabel": "EVD-FOREIGN-01",
        }
        res_invalid = self.client.post(f"/api/v1/reports/{report.id}/evidence/", invalid_payload, format="json")
        self.assertEqual(res_invalid.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Cross-project integrity violation", str(res_invalid.data))

    def test_03_separation_of_duties_approval_rejection(self):
        """Guarantees author cannot self-approve or self-publish their own report."""
        report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="Pavement Surface Quality Audit",
        )

        # 1. Author submits for review
        self.client.force_authenticate(user=self.engineer_user)
        res_sub = self.client.post(
            f"/api/v1/reports/{report.id}/review/",
            {"action": "submit", "comments": "Draft completed with verified slump tests."},
            format="json",
        )
        self.assertEqual(res_sub.status_code, status.HTTP_200_OK)
        report.refresh_from_db()
        self.assertEqual(report.status, ReportStatus.IN_REVIEW)

        # 2. Author attempts to self-approve -> Must fail with PermissionDenied
        res_self_appr = self.client.post(
            f"/api/v1/reports/{report.id}/review/",
            {"action": "approve", "comments": "Self-approval attempt."},
            format="json",
        )
        self.assertEqual(res_self_appr.status_code, status.HTTP_403_FORBIDDEN)

        # 3. Author attempts to self-publish -> Must fail with PermissionDenied
        res_self_pub = self.client.post(
            f"/api/v1/reports/{report.id}/publish/",
            {"releaseNotes": "Self-publish attempt."},
            format="json",
        )
        self.assertEqual(res_self_pub.status_code, status.HTTP_403_FORBIDDEN)

    def test_04_supervising_reviewer_approval_workflow(self):
        """Verifies supervising engineer can review, request changes, and approve reports."""
        report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="LCR Coastal Pier Structural Integrity Audit",
        )
        submit_report_for_review(report, user=self.engineer_user)

        self.client.force_authenticate(user=self.pm_user)

        # 1. Request Changes
        res_changes = self.client.post(
            f"/api/v1/reports/{report.id}/review/",
            {"action": "request_changes", "comments": "Please attach subgrade moisture density curve."},
            format="json",
        )
        self.assertEqual(res_changes.status_code, status.HTTP_200_OK)
        report.refresh_from_db()
        self.assertEqual(report.status, ReportStatus.CHANGES_REQUESTED)

        # 2. Re-submit by engineer
        submit_report_for_review(report, user=self.engineer_user)
        report.refresh_from_db()
        self.assertEqual(report.status, ReportStatus.IN_REVIEW)

        # 3. Formal Approval by PM
        res_appr = self.client.post(
            f"/api/v1/reports/{report.id}/review/",
            {"action": "approve", "comments": "Approved. ASTM C39 compliance satisfied."},
            format="json",
        )
        self.assertEqual(res_appr.status_code, status.HTTP_200_OK)
        report.refresh_from_db()
        self.assertEqual(report.status, ReportStatus.APPROVED)
        self.assertEqual(report.approved_by, self.pm_user)

    def test_05_formal_publication_and_immutability_locking(self):
        """Validates release, immutable locking, content snapshotting, and automatic PDF/DOCX generation."""
        report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="LCR Bridge Girder Load Testing Statutory Report",
            executive_summary="Girder deflection under 60-tonne test load remained within 2.4mm allowable limit.",
        )
        link_evidence_to_report(report, submission=self.submission_1, attachment=self.attachment_1, citation_label="EVD-01")
        submit_report_for_review(report, user=self.engineer_user)
        approve_report(report, reviewer=self.pm_user)

        # Admin or PM publishes report
        self.client.force_authenticate(user=self.admin_user)
        res_pub = self.client.post(
            f"/api/v1/reports/{report.id}/publish/",
            {"releaseNotes": "Officially released to Federal Ministry of Works and Stakeholders."},
            format="json",
        )
        self.assertEqual(res_pub.status_code, status.HTTP_200_OK)
        pub_data = res_pub.data["data"]

        # Check Report state
        report.refresh_from_db()
        self.assertEqual(report.status, ReportStatus.PUBLISHED)
        self.assertIsNotNone(report.published_at)
        self.assertIsNotNone(report.locked_at)

        # Check Version snapshot immutability
        version = report.versions.get(version_number=1)
        self.assertTrue(version.is_immutable)
        self.assertTrue(len(version.checksum_sha256) == 64)
        self.assertIn("sections", version.content_snapshot)
        self.assertIn("evidence_links", version.content_snapshot)

        # Check GeneratedDocument records
        gen_docs = report.generated_documents.all()
        self.assertTrue(gen_docs.filter(document_type=DocumentType.PDF).exists())
        self.assertTrue(gen_docs.filter(document_type=DocumentType.DOCX).exists())

        pdf_doc = gen_docs.filter(document_type=DocumentType.PDF).first()
        self.assertEqual(pdf_doc.checksum_sha256, version.checksum_sha256)
        self.assertGreater(pdf_doc.file_size_bytes, 2000)

    def test_06_immutable_version_tamper_rejection(self):
        """Asserts in-place edits to released immutable reports are rejected."""
        report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="LCR Coastal Environmental Compliance Dossier",
        )
        submit_report_for_review(report, user=self.engineer_user)
        approve_report(report, reviewer=self.pm_user)
        publish_report(report, user=self.pm_user)

        # Attempt in-place PATCH on published report
        self.client.force_authenticate(user=self.engineer_user)
        res_patch = self.client.patch(
            f"/api/v1/reports/{report.id}/",
            {"title": "Tampered Title Attempt", "executiveSummary": "Unauthorized modification."},
            format="json",
        )
        self.assertEqual(res_patch.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("immutable", str(res_patch.data).lower())

    def test_07_version_bump_and_revision_cycle(self):
        """Validates bumping version from v1.0 to v2.0 with change summary tracking."""
        report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="LCR Coastal Asphalt Wearing Course Test Report",
        )
        submit_report_for_review(report, user=self.engineer_user)
        approve_report(report, reviewer=self.pm_user)
        publish_report(report, user=self.pm_user)

        self.assertEqual(report.current_version_number, 1)

        # Engineer requests version bump
        self.client.force_authenticate(user=self.engineer_user)
        bump_payload = {
            "createNewVersion": True,
            "changeSummary": "Amended with supplementary Marshall stability core samples from Chainage 18+000.",
            "title": "LCR Coastal Asphalt Wearing Course Test Report (Rev 2)",
        }
        res_bump = self.client.patch(f"/api/v1/reports/{report.id}/", bump_payload, format="json")
        self.assertEqual(res_bump.status_code, status.HTTP_200_OK)

        report.refresh_from_db()
        self.assertEqual(report.current_version_number, 2)
        self.assertEqual(report.status, ReportStatus.DRAFT)
        self.assertIsNone(report.locked_at)

        # Version 1 remains immutable, Version 2 is editable
        v1 = report.versions.get(version_number=1)
        v2 = report.versions.get(version_number=2)
        self.assertTrue(v1.is_immutable)
        self.assertFalse(v2.is_immutable)
        self.assertEqual(v2.change_summary, bump_payload["changeSummary"])

    def test_08_binary_pdf_rendering_and_watermark_inspection(self):
        """Validates ReportLab PDF generation: magic bytes, page layout, watermark, and tables."""
        report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="Lagos-Calabar Coastal Highway — Monthly Executive Dossier",
            executive_summary="All work packages completed milestone gate requirements with zero critical safety non-conformances.",
        )
        link_evidence_to_report(report, submission=self.submission_1, attachment=self.attachment_1, citation_label="EVD-01")

        # 1. Draft rendering with DRAFT watermark
        gen_doc_draft, pdf_bytes_draft = generate_report_document(report, document_type=DocumentType.PDF, user=self.engineer_user)
        self.assertTrue(pdf_bytes_draft.startswith(b"%PDF-"))
        self.assertGreater(len(pdf_bytes_draft), 3000)
        self.assertEqual(gen_doc_draft.mime_type, "application/pdf")
        self.assertEqual(gen_doc_draft.checksum_sha256, hashlib.sha256(pdf_bytes_draft).hexdigest())

        # 2. Published rendering with OFFICIAL AUDIT watermark
        submit_report_for_review(report, user=self.engineer_user)
        approve_report(report, reviewer=self.pm_user)
        publish_report(report, user=self.pm_user)

        gen_doc_pub, pdf_bytes_pub = generate_report_document(report, document_type=DocumentType.PDF, user=self.pm_user)
        self.assertTrue(pdf_bytes_pub.startswith(b"%PDF-"))
        self.assertIn("OFFICIAL", gen_doc_pub.watermark_text)

    def test_09_binary_docx_rendering_and_structure(self):
        """Validates python-docx Microsoft Word export structure and properties."""
        report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="LCR Coastal Geotechnical Borehole Analysis",
            executive_summary="Subsurface strata confirms stiff sandy clay layer adequate for bored piling.",
        )
        link_evidence_to_report(report, submission=self.submission_1, attachment=self.attachment_1, citation_label="EVD-GEO-01")

        gen_doc, docx_bytes = generate_report_document(report, document_type=DocumentType.DOCX, user=self.engineer_user)

        # Magic bytes for ZIP (.docx package)
        self.assertTrue(docx_bytes.startswith(b"PK\x03\x04"))
        self.assertGreater(len(docx_bytes), 3000)
        self.assertEqual(gen_doc.mime_type, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")

        # Verify Word document loads cleanly
        from docx import Document as WordDoc
        doc = WordDoc(BytesIO(docx_bytes))
        paragraphs = [p.text for p in doc.paragraphs if p.text]
        self.assertTrue(any("CIVORA INFRASTRUCTURE CONTROL" in p for p in paragraphs))
        self.assertTrue(any("LCR Coastal Geotechnical Borehole Analysis" in p for p in paragraphs))

    def test_10_cryptographic_checksum_and_verification_endpoint(self):
        """Verifies public document integrity verification via SHA-256 fingerprint."""
        report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="LCR Coastal Stormwater Drainage Network Completion Audit",
        )
        submit_report_for_review(report, user=self.engineer_user)
        approve_report(report, reviewer=self.pm_user)
        publish_report(report, user=self.pm_user)

        pdf_doc = report.generated_documents.filter(document_type=DocumentType.PDF).first()
        checksum = pdf_doc.checksum_sha256

        # Public verification endpoint
        self.client.force_authenticate(user=None)  # unauthenticated public access
        res_verify = self.client.get(f"/api/v1/documents/verify/{checksum}/")
        self.assertEqual(res_verify.status_code, status.HTTP_200_OK)
        data = res_verify.data["data"]
        self.assertTrue(data["verified"])
        self.assertTrue(data["tamper_evident_valid"])
        self.assertEqual(data["checksum_sha256"], checksum)
        self.assertEqual(data["project"]["code"], self.project_a.code)

        # Invalid checksum
        res_invalid = self.client.get("/api/v1/documents/verify/ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff/")
        self.assertEqual(res_invalid.status_code, status.HTTP_404_NOT_FOUND)
        self.assertFalse(res_invalid.data["data"]["verified"])

    def test_11_stakeholder_privacy_shield(self):
        """Validates external stakeholders cannot access unreleased drafts or download draft PDFs."""
        # 1. Draft Report
        draft_report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="LCR Internal Preliminary Incident Log",
        )
        draft_doc, _ = generate_report_document(draft_report, document_type=DocumentType.PDF, user=self.engineer_user)

        # 2. Published Report
        pub_report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="LCR Milestone Gate 02 Formal Release",
        )
        submit_report_for_review(pub_report, user=self.engineer_user)
        approve_report(pub_report, reviewer=self.pm_user)
        publish_report(pub_report, user=self.pm_user)
        pub_doc = pub_report.generated_documents.filter(document_type=DocumentType.PDF).first()

        # Stakeholder listing reports
        self.client.force_authenticate(user=self.stakeholder_user)
        res_list = self.client.get("/api/v1/reports/")
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        report_ids = [r["id"] for r in res_list.data["data"]["reports"]]
        self.assertIn(str(pub_report.id), report_ids)
        self.assertNotIn(str(draft_report.id), report_ids)

        # Stakeholder accessing draft details -> Forbidden
        res_draft_detail = self.client.get(f"/api/v1/reports/{draft_report.id}/")
        self.assertEqual(res_draft_detail.status_code, status.HTTP_403_FORBIDDEN)

        # Stakeholder downloading draft PDF -> Forbidden
        res_draft_dl = self.client.get(f"/api/v1/documents/download/{draft_doc.id}/")
        self.assertEqual(res_draft_dl.status_code, status.HTTP_403_FORBIDDEN)

        # Stakeholder downloading published PDF -> Success
        res_pub_dl = self.client.get(f"/api/v1/documents/download/{pub_doc.id}/")
        self.assertEqual(res_pub_dl.status_code, status.HTTP_200_OK)
        self.assertEqual(res_pub_dl["X-Checksum-SHA256"], pub_doc.checksum_sha256)

    def test_12_tenant_isolation_boundary(self):
        """Validates users from Org B cannot view or download reports from Org A."""
        report_a = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="LCR Confidential Contractual Report",
        )
        doc_a, _ = generate_report_document(report_a, document_type=DocumentType.PDF, user=self.engineer_user)

        self.client.force_authenticate(user=self.org_b_user)

        # Org B user trying to GET Org A report
        res_rep = self.client.get(f"/api/v1/reports/{report_a.id}/")
        self.assertEqual(res_rep.status_code, status.HTTP_404_NOT_FOUND)

        # Org B user trying to download Org A document
        res_doc = self.client.get(f"/api/v1/documents/download/{doc_a.id}/")
        self.assertEqual(res_doc.status_code, status.HTTP_404_NOT_FOUND)

    def test_13_audit_trail_completeness(self):
        """Verifies end-to-end audit logging for report lifecycle events."""
        report = create_report_from_template(
            project=self.project_a,
            user=self.engineer_user,
            title="Audit Trail Verification Report",
        )
        link_evidence_to_report(report, submission=self.submission_1, attachment=self.attachment_1)
        submit_report_for_review(report, user=self.engineer_user)
        approve_report(report, reviewer=self.pm_user)
        publish_report(report, user=self.pm_user)

        actions = list(
            AuditLog.objects.filter(project=self.project_a).values_list("action", flat=True)
        )
        self.assertIn("reports.created", actions)
        self.assertIn("reports.evidence_linked", actions)
        self.assertIn("reports.submitted_for_review", actions)
        self.assertIn("reports.approved", actions)
        self.assertIn("reports.published", actions)
        self.assertIn("document.pdf.generated", actions)
