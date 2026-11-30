"""HTTP views for Reporting Engine & Templates (Phase 8)."""
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.views import APIView

from apps.access_control.models import SystemRoleSlug
from apps.access_control.permissions import IsTenantMember
from apps.access_control.selectors import user_has_project_permission
from apps.access_control.services import (
    enforce_project_permission,
    enforce_report_approval_separation_of_duties,
)
from apps.audit.services import record_audit_event
from apps.document_management.models import DocumentType, GeneratedDocument
from apps.document_management.services import (
    generate_report_document,
    package_dossier_zip,
)
from apps.evidence.models import SubmissionAttachment
from apps.organizations.models import Organization
from apps.projects.models import Project
from apps.projects.selectors import get_authorized_projects_for_user
from apps.submissions.models import Submission
from common.responses import api_success
from .models import (
    Report,
    ReportEvidenceLink,
    ReportSection,
    ReportStatus,
    ReportTemplate,
    ReportType,
    ReportVersion,
)
from .serializers import (
    ReportCreateSerializer,
    ReportEvidenceLinkCreateSerializer,
    ReportRenderRequestSerializer,
    ReportReviewActionSerializer,
    ReportSerializer,
    ReportTemplateSerializer,
)
from .services import (
    approve_report,
    auto_populate_evidence_for_period,
    bump_report_version,
    create_report_from_template,
    link_evidence_to_report,
    publish_report,
    request_report_changes,
    submit_report_for_review,
)


def serialize_report(report: Report) -> dict:
    """Standardized serialization mapping database Report model to Frontend contracts."""
    status_map = {
        ReportStatus.DRAFT: "draft",
        ReportStatus.IN_REVIEW: "review",
        ReportStatus.CHANGES_REQUESTED: "changes_requested",
        ReportStatus.APPROVED: "approved",
        ReportStatus.PUBLISHED: "released",
        ReportStatus.ARCHIVED: "released",
    }
    fe_status = status_map.get(report.status, "draft")
    start_str = report.reporting_period_start.isoformat() if report.reporting_period_start else ""
    end_str = report.reporting_period_end.isoformat() if report.reporting_period_end else ""
    period_fmt = f"{start_str} to {end_str}" if start_str and end_str else "Ongoing Milestone"

    sections_data = [
        {
            "id": str(s.id),
            "sectionKey": s.section_key,
            "title": s.title,
            "content": s.content_markdown,
            "orderIndex": s.order_index,
            "isRequired": True,
            "isCompleted": bool(s.content_markdown.strip()),
            "aiAssisted": s.ai_assisted,
            "structured_data": s.structured_data,
        }
        for s in report.sections.all()
    ]

    versions_data = [
        {
            "id": str(v.id),
            "versionNumber": f"v{v.version_number}.0",
            "createdAt": v.created_at.isoformat() if v.created_at else "",
            "createdBy": v.created_by.full_name if v.created_by else "Project Engineer",
            "summary": v.change_summary,
            "isImmutable": v.is_immutable,
            "checksumSha256": v.checksum_sha256,
            "exportPdfUrl": v.export_pdf_url,
            "exportDocxUrl": v.export_docx_url,
        }
        for v in report.versions.select_related("created_by").all()
    ]

    evidence_data = [
        {
            "id": str(e.id),
            "citationLabel": e.citation_label,
            "submissionId": str(e.submission_id) if e.submission_id else None,
            "submissionCode": e.submission.code if e.submission else "FIELD-REC",
            "submissionTitle": e.submission.title if e.submission else "Field Telemetry",
            "attachmentId": str(e.attachment_id) if e.attachment_id else None,
            "notes": e.notes,
            "createdAt": e.created_at.isoformat() if e.created_at else "",
        }
        for e in report.evidence_links.select_related("submission", "attachment").all()
    ]

    author_name = report.prepared_by.full_name if report.prepared_by else (
        report.project.lead_engineer_name if report.project else "Project Engineer"
    )
    author_title = report.prepared_by.job_title if report.prepared_by and report.prepared_by.job_title else "Lead Project Engineer"
    approver_name = report.approved_by.full_name if report.approved_by else None

    # Get latest document URLs if any
    latest_pdf_doc = report.generated_documents.filter(document_type=DocumentType.PDF).first()
    latest_docx_doc = report.generated_documents.filter(document_type=DocumentType.DOCX).first()

    return {
        "id": str(report.id),
        "reportNumber": report.reference_code,
        "reference_code": report.reference_code,
        "projectId": str(report.project_id),
        "projectName": report.project.name if report.project else "",
        "projectCode": report.project.code if report.project else "",
        "title": report.title,
        "reportType": report.get_report_type_display(),
        "report_type": report.report_type,
        "status": fe_status,
        "workflowStatus": report.status,
        "period": period_fmt,
        "reportingPeriodStart": start_str,
        "reportingPeriodEnd": end_str,
        "periodFormatted": period_fmt,
        "generatedBy": author_name,
        "createdById": str(report.prepared_by_id) if report.prepared_by_id else "",
        "createdByName": author_name,
        "authorTitle": author_title,
        "approvedBy": approver_name,
        "releasedBy": approver_name if report.published_at else None,
        "releasedAt": report.published_at.isoformat() if report.published_at else None,
        "currentVersion": f"v{report.current_version_number}.0",
        "current_version_number": report.current_version_number,
        "sourceSubmissionsCount": len(evidence_data),
        "linkedEvidenceCount": len(evidence_data),
        "executiveSummary": report.executive_summary,
        "sections": sections_data,
        "versions": versions_data,
        "evidenceLinks": evidence_data,
        "lastSavedAt": report.updated_at.isoformat() if report.updated_at else "",
        "downloadPdfUrl": f"/api/v1/documents/download/{latest_pdf_doc.id}/" if latest_pdf_doc else None,
        "downloadDocxUrl": f"/api/v1/documents/download/{latest_docx_doc.id}/" if latest_docx_doc else None,
        "checksumSha256": latest_pdf_doc.checksum_sha256 if latest_pdf_doc else (
            report.versions.order_by("-version_number").first().checksum_sha256 if report.versions.exists() else ""
        ),
    }


def serialize_template(tpl: ReportTemplate) -> dict:
    return {
        "id": str(tpl.id),
        "name": tpl.name,
        "code": tpl.code,
        "category": tpl.report_type,
        "description": tpl.description,
        "sectionsCount": len(tpl.default_sections or []),
        "defaultSections": tpl.default_sections or [],
        "isSystemDefault": tpl.is_system_default,
        "status": "active" if tpl.is_active else "draft",
        "lastUpdated": tpl.updated_at.strftime("%Y-%m-%d") if tpl.updated_at else "",
    }


class ReportListCreateView(APIView):
    """GET, POST /api/v1/reports/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Reports"], summary="List project reports")
    def get(self, request):
        if request.user.is_platform_admin and not request.headers.get("X-Organization-ID"):
            qs = Report.objects.select_related(
                "project", "prepared_by", "approved_by", "template"
            ).prefetch_related("sections", "versions__created_by", "evidence_links", "generated_documents")
        else:
            authorized_projects = get_authorized_projects_for_user(
                user=request.user,
                organization_id=request.organization.id,
            )
            qs = Report.objects.filter(
                organization=request.organization,
                project__in=authorized_projects,
            ).select_related(
                "project", "prepared_by", "approved_by", "template"
            ).prefetch_related("sections", "versions__created_by", "evidence_links", "generated_documents")

            # Stakeholder Privacy Shield: Stakeholders only see released/approved reports
            membership = getattr(request, "organization_membership", None)
            if (
                membership
                and membership.role.slug == SystemRoleSlug.READ_ONLY_STAKEHOLDER
                and not request.user.is_platform_admin
            ):
                qs = qs.filter(status__in=[ReportStatus.APPROVED, ReportStatus.PUBLISHED])

        project_id = request.query_params.get("projectId")
        if project_id and project_id != "all":
            qs = qs.filter(project_id=project_id)

        rep_status = request.query_params.get("status")
        if rep_status:
            qs = qs.filter(status=rep_status)

        reports_list = [serialize_report(r) for r in qs]
        return api_success(data={"reports": reports_list})

    @extend_schema(tags=["Reports"], summary="Create a new project report draft from template")
    def post(self, request):
        if not request.user.is_platform_admin:
            membership = getattr(request, "organization_membership", None)
            if membership and membership.role.slug == SystemRoleSlug.READ_ONLY_STAKEHOLDER:
                raise PermissionDenied("Read-only stakeholders cannot author reports.")

        serializer = ReportCreateSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        org = getattr(request, "organization", None)
        project_id = validated["projectId"]

        if request.user.is_platform_admin and not org:
            project = Project.objects.filter(id=project_id).first()
            if not project:
                raise ValidationError({"projectId": ["A valid authorized project is required to create a report."]})
            org = project.organization
        else:
            if not org:
                raise PermissionDenied("Organization context is required.")
            authorized_projects = get_authorized_projects_for_user(user=request.user, organization_id=org.id)
            project = authorized_projects.filter(id=project_id).first()
            if not project:
                raise ValidationError({"projectId": ["A valid authorized project is required to create a report."]})

        template = None
        template_id = validated.get("templateId")
        if template_id:
            template = ReportTemplate.objects.filter(organization=org, id=template_id).first()

        report = create_report_from_template(
            project=project,
            template=template,
            user=request.user,
            title=validated.get("title"),
            report_type=validated.get("reportType", ReportType.WEEKLY_PROGRESS),
            period_start=validated.get("reportingPeriodStart"),
            period_end=validated.get("reportingPeriodEnd"),
            executive_summary=validated.get("executiveSummary", ""),
            custom_sections=validated.get("sections"),
        )

        # Auto-link baseline evidence if available
        auto_populate_evidence_for_period(report, user=request.user, limit=5)

        return api_success(
            data=serialize_report(report),
            message="Report draft created successfully.",
            status_code=status.HTTP_201_CREATED,
        )


def get_report_for_request(request, report_id) -> Report:
    """Helper to retrieve report respecting platform admin and tenant/project scoping."""
    if request.user.is_platform_admin and not request.headers.get("X-Organization-ID"):
        return get_object_or_404(Report, id=report_id)

    authorized_projects = get_authorized_projects_for_user(
        user=request.user,
        organization_id=request.organization.id,
    )
    return get_object_or_404(
        Report.objects.filter(
            organization=request.organization,
            project__in=authorized_projects,
        ),
        id=report_id,
    )


class ReportDetailView(APIView):
    """GET, PATCH, DELETE /api/v1/reports/<uuid:report_id>/"""

    permission_classes = [IsTenantMember]

    def _get_report(self, request, report_id) -> Report:
        return get_report_for_request(request, report_id)

    @extend_schema(tags=["Reports"], summary="Get report details by ID")
    def get(self, request, report_id):
        report = self._get_report(request, report_id)
        if not request.user.is_platform_admin:
            can_draft_or_review = user_has_project_permission(
                request.user,
                report.organization_id,
                report.project_id,
                "reports.draft",
            ) or user_has_project_permission(
                request.user,
                report.organization_id,
                report.project_id,
                "reports.review",
            )
            # Stakeholder Privacy Shield
            if not can_draft_or_review and report.status not in (
                ReportStatus.APPROVED,
                ReportStatus.PUBLISHED,
            ):
                record_audit_event(
                    action="rbac.permission_denied",
                    target_type="Report",
                    target_id=str(report.id),
                    actor=request.user,
                    organization=report.organization,
                    project=report.project,
                    metadata={"reason": "stakeholder_unreleased_report_access", "status": report.status},
                )
                raise PermissionDenied("Read-only stakeholders can only access approved or released reports.")

        return api_success(data=serialize_report(report))

    @extend_schema(tags=["Reports"], summary="Update report sections, version, or narrative")
    def patch(self, request, report_id):
        report = self._get_report(request, report_id)

        # Immutability Check: Released reports cannot be patched directly
        if report.status == ReportStatus.PUBLISHED and not request.data.get("createNewVersion"):
            raise ValidationError(
                "This report has been released and is immutable. "
                "To make changes, submit with createNewVersion=True to bump the version."
            )

        body = request.data or {}

        # Permission check
        if not request.user.is_platform_admin:
            can_edit = user_has_project_permission(
                request.user,
                report.organization_id,
                report.project_id,
                "reports.draft",
            ) or user_has_project_permission(
                request.user,
                report.organization_id,
                report.project_id,
                "reports.review",
            )
            if not can_edit:
                enforce_project_permission(
                    user=request.user,
                    organization=report.organization,
                    project=report.project,
                    permission_codename="reports.draft",
                    target_type="Report",
                    target_id=str(report.id),
                )

        if "title" in body:
            report.title = body["title"]
        if "executiveSummary" in body:
            report.executive_summary = body["executiveSummary"]
        if "reportingPeriodStart" in body:
            report.reporting_period_start = body["reportingPeriodStart"]
        if "reportingPeriodEnd" in body:
            report.reporting_period_end = body["reportingPeriodEnd"]

        # Version bump request
        if body.get("createNewVersion"):
            summary = body.get("changeSummary") or f"Version {report.current_version_number + 1}.0 revision"
            bump_report_version(report=report, user=request.user, change_summary=summary)

        # Update sections
        if isinstance(body.get("sections"), list):
            for idx, sec_data in enumerate(body["sections"], start=1):
                sec_id = sec_data.get("id")
                sec_obj = report.sections.filter(id=sec_id).first() if sec_id and len(str(sec_id)) == 36 else None
                if sec_obj:
                    sec_obj.title = sec_data.get("title", sec_obj.title)
                    sec_obj.content_markdown = sec_data.get("content", sec_obj.content_markdown)
                    if "aiAssisted" in sec_data:
                        sec_obj.ai_assisted = sec_data["aiAssisted"]
                    if "structured_data" in sec_data:
                        sec_obj.structured_data = sec_data["structured_data"]
                    sec_obj.save()
                else:
                    ReportSection.objects.create(
                        organization=report.organization,
                        project=report.project,
                        report=report,
                        section_key=sec_data.get("sectionKey") or f"sec_{idx}",
                        title=sec_data.get("title") or f"Section {idx}",
                        order_index=idx,
                        content_markdown=sec_data.get("content") or "",
                        ai_assisted=sec_data.get("aiAssisted", False),
                        structured_data=sec_data.get("structured_data", {}),
                    )

        report.save()

        record_audit_event(
            action="reports.updated",
            target_type="Report",
            target_id=str(report.id),
            actor=request.user,
            organization=report.organization,
            project=report.project,
            metadata={"reference_code": report.reference_code, "status": report.status},
        )
        return api_success(data=serialize_report(report), message="Report updated successfully.")


class ReportReviewActionView(APIView):
    """POST /api/v1/reports/<uuid:report_id>/review/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Reports"], summary="Submit for review, approve, or request changes on a report")
    def post(self, request, report_id):
        report = get_report_for_request(request, report_id)

        serializer = ReportReviewActionSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        action = serializer.validated_data["action"]
        comments = serializer.validated_data.get("comments", "")

        if action == "submit":
            updated = submit_report_for_review(report=report, user=request.user, review_notes=comments)
            msg = "Report submitted for supervising review."
        elif action == "request_changes":
            updated = request_report_changes(report=report, reviewer=request.user, change_comments=comments)
            msg = "Changes requested on report."
        elif action == "approve":
            updated = approve_report(report=report, reviewer=request.user, approval_notes=comments)
            msg = "Report approved by supervising engineer."
        else:
            raise ValidationError(f"Unknown action: {action}")

        return api_success(data=serialize_report(updated), message=msg)


class ReportPublishView(APIView):
    """POST /api/v1/reports/<uuid:report_id>/publish/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Reports"], summary="Formally publish and release a report with PDF/DOCX generation")
    def post(self, request, report_id):
        report = get_report_for_request(request, report_id)

        notes = request.data.get("releaseNotes", "")
        updated_report, pdf_doc, docx_doc = publish_report(report=report, user=request.user, release_notes=notes)

        return api_success(
            data={
                "report": serialize_report(updated_report),
                "pdfDocumentId": str(pdf_doc.id),
                "docxDocumentId": str(docx_doc.id),
                "checksumSha256": pdf_doc.checksum_sha256,
            },
            message="Report published and sealed successfully.",
        )


class ReportEvidenceLinkView(APIView):
    """POST /api/v1/reports/<uuid:report_id>/evidence/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Reports"], summary="Link a verified field submission or attachment to the report")
    def post(self, request, report_id):
        report = get_report_for_request(request, report_id)

        serializer = ReportEvidenceLinkCreateSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        sub_obj = None
        if validated.get("submissionId"):
            sub_obj = get_object_or_404(Submission, id=validated["submissionId"])

        att_obj = None
        if validated.get("attachmentId"):
            att_obj = get_object_or_404(SubmissionAttachment, id=validated["attachmentId"])

        sec_obj = None
        if validated.get("sectionId"):
            sec_obj = get_object_or_404(ReportSection, id=validated["sectionId"])

        link = link_evidence_to_report(
            report=report,
            submission=sub_obj,
            attachment=att_obj,
            section=sec_obj,
            citation_label=validated.get("citationLabel", ""),
            notes=validated.get("notes", ""),
            user=request.user,
        )

        return api_success(
            data={"id": str(link.id), "citationLabel": link.citation_label},
            message="Evidence citation linked to report.",
            status_code=status.HTTP_201_CREATED,
        )


class ReportRenderView(APIView):
    """POST /api/v1/reports/<uuid:report_id>/render/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Reports"], summary="On-demand rendering of PDF, DOCX, or complete ZIP dossier")
    def post(self, request, report_id):
        report = get_report_for_request(request, report_id)

        serializer = ReportRenderRequestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        fmt = serializer.validated_data.get("format", "pdf")
        watermark = serializer.validated_data.get("watermark")

        if fmt == "pdf":
            gen_doc, _ = generate_report_document(report, document_type=DocumentType.PDF, user=request.user, watermark_text=watermark)
        elif fmt == "docx":
            gen_doc, _ = generate_report_document(report, document_type=DocumentType.DOCX, user=request.user, watermark_text=watermark)
        elif fmt == "zip":
            gen_doc, _ = package_dossier_zip(report, user=request.user)
        else:
            raise ValidationError(f"Unsupported format: {fmt}")

        return api_success(
            data={
                "documentId": str(gen_doc.id),
                "title": gen_doc.title,
                "documentType": gen_doc.document_type,
                "fileSizeBytes": gen_doc.file_size_bytes,
                "checksumSha256": gen_doc.checksum_sha256,
                "downloadUrl": f"/api/v1/documents/download/{gen_doc.id}/",
            },
            message=f"{fmt.upper()} document rendered successfully.",
        )


class ReportTemplateListCreateView(APIView):
    """GET, POST /api/v1/reports/templates/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Reports"], summary="List organization report templates")
    def get(self, request):
        if request.user.is_platform_admin and not request.headers.get("X-Organization-ID"):
            qs = ReportTemplate.objects.all()
        else:
            qs = ReportTemplate.objects.filter(organization=request.organization)
        return api_success(data=[serialize_template(t) for t in qs])

    @extend_schema(tags=["Reports"], summary="Create an organization report template")
    def post(self, request):
        body = request.data or {}
        org = getattr(request, "organization", None)
        if not org and request.user.is_platform_admin:
            org = Organization.objects.first()
        if not org:
            raise PermissionDenied("Organization context is required.")
        code = (body.get("code") or f"TPL-{int(timezone.now().timestamp()) % 10000}").upper()
        tpl = ReportTemplate.objects.create(
            organization=org,
            name=body.get("name") or "Standard Engineering Progress Template",
            code=code,
            report_type=body.get("report_type") or ReportType.WEEKLY_PROGRESS,
            description=body.get("description") or "",
            default_sections=body.get("defaultSections") or [],
            created_by=request.user,
        )
        return api_success(
            data=serialize_template(tpl),
            message="Report template created successfully.",
            status_code=status.HTTP_201_CREATED,
        )


class ReportTemplateDetailView(APIView):
    """GET, PATCH /api/v1/reports/templates/<uuid:template_id>/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Reports"], summary="Get report template by ID")
    def get(self, request, template_id):
        if request.user.is_platform_admin and not request.headers.get("X-Organization-ID"):
            tpl = get_object_or_404(ReportTemplate, id=template_id)
        else:
            tpl = get_object_or_404(ReportTemplate, id=template_id, organization=request.organization)
        return api_success(data=serialize_template(tpl))

    @extend_schema(tags=["Reports"], summary="Update report template")
    def patch(self, request, template_id):
        if request.user.is_platform_admin and not request.headers.get("X-Organization-ID"):
            tpl = get_object_or_404(ReportTemplate, id=template_id)
        else:
            tpl = get_object_or_404(ReportTemplate, id=template_id, organization=request.organization)
        body = request.data or {}
        if "name" in body:
            tpl.name = body["name"]
        if "description" in body:
            tpl.description = body["description"]
        if "defaultSections" in body:
            tpl.default_sections = body["defaultSections"]
        if "isActive" in body:
            tpl.is_active = body["isActive"]
        tpl.save()
        return api_success(data=serialize_template(tpl), message="Report template updated.")
