"""
Reporting Engine Services (Phase 8 — Report Generation and Document Management).
Provides template instantiation, evidence linkage, lifecycle state transitions,
separation of duties enforcement, immutable version snapshotting, and export orchestration.
"""
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.access_control.services import (
    enforce_project_permission,
    enforce_report_approval_separation_of_duties,
)
from apps.audit.services import record_audit_event
from apps.document_management.models import DocumentType, GeneratedDocument
from apps.document_management.services import generate_report_document
from apps.evidence.models import SubmissionAttachment
from apps.submissions.models import Submission, SubmissionStatus
from .models import (
    Report,
    ReportEvidenceLink,
    ReportSection,
    ReportStatus,
    ReportTemplate,
    ReportType,
    ReportVersion,
)


def generate_report_reference_code(project, report_type: str = ReportType.WEEKLY_PROGRESS) -> str:
    """Generates unique statutory reference code, e.g. REP-LCR-S2-2611-042."""
    now_str = timezone.now().strftime("%y%m")
    prefix_map = {
        ReportType.DAILY_FIELD: "DFR",
        ReportType.WEEKLY_PROGRESS: "WPR",
        ReportType.MONTHLY_EXECUTIVE: "MER",
        ReportType.INCIDENT_INVESTIGATION: "IIR",
        ReportType.QA_QC_COMPLIANCE: "QAC",
        ReportType.STAKEHOLDER_BRIEF: "SOB",
    }
    prefix = prefix_map.get(report_type, "REP")
    base_code = f"{prefix}-{project.code}-{now_str}"
    count = Report.objects.filter(project=project, reference_code__startswith=base_code).count()
    return f"{base_code}-{count + 1:03d}"


@transaction.atomic
def create_report_from_template(
    project,
    template: Optional[ReportTemplate] = None,
    user=None,
    title: Optional[str] = None,
    report_type: str = ReportType.WEEKLY_PROGRESS,
    period_start: Optional[date] = None,
    period_end: Optional[date] = None,
    executive_summary: str = "",
    custom_sections: Optional[List[Dict[str, Any]]] = None,
) -> Report:
    """
    Instantiates a new Report draft from a template or default specification.
    """
    ref_code = generate_report_reference_code(project, report_type)
    default_title = (
        title
        or (f"{project.name} — {template.name}" if template else f"{project.name} — Engineering Progress Report")
    )

    report = Report.objects.create(
        organization=project.organization,
        project=project,
        template=template,
        reference_code=ref_code,
        title=default_title,
        report_type=report_type,
        status=ReportStatus.DRAFT,
        reporting_period_start=period_start,
        reporting_period_end=period_end,
        current_version_number=1,
        executive_summary=executive_summary,
        prepared_by=user,
    )

    # Create initial version 1 snapshot
    version = ReportVersion.objects.create(
        organization=project.organization,
        project=project,
        report=report,
        version_number=1,
        change_summary="Initial report draft initialized from statutory template.",
        created_by=user,
    )

    # Populate sections from template or default statutory structure
    sections_source = []
    if custom_sections:
        sections_source = custom_sections
    elif template and template.default_sections:
        sections_source = template.default_sections
    else:
        sections_source = [
            {"section_key": "exec_summary", "title": "1. Executive Summary & Site Progress Overview", "content": executive_summary},
            {"section_key": "physical_works", "title": "2. Physical Works Progress & Milestone Status", "content": ""},
            {"section_key": "qa_qc_materials", "title": "3. QA/QC Materials Testing & Quality Assurance", "content": ""},
            {"section_key": "hse_compliance", "title": "4. HSE Compliance, Weather & Environmental Logs", "content": ""},
            {"section_key": "statutory_citations", "title": "5. Statutory Evidence & Telemetry Citations", "content": ""},
        ]

    for idx, sec in enumerate(sections_source, start=1):
        ReportSection.objects.create(
            organization=project.organization,
            project=project,
            report=report,
            report_version=version,
            section_key=sec.get("section_key") or sec.get("sectionKey") or f"sec_{idx}",
            title=sec.get("title") or f"Section {idx}",
            order_index=idx,
            content_markdown=sec.get("content") or sec.get("defaultContent") or "",
            structured_data=sec.get("structured_data") or {},
            ai_assisted=sec.get("ai_assisted") or sec.get("aiAssisted") or False,
        )

    record_audit_event(
        action="reports.created",
        target_type="Report",
        target_id=str(report.id),
        actor=user,
        organization=project.organization,
        project=project,
        metadata={"reference_code": ref_code, "template_id": str(template.id) if template else None},
    )

    return report


def link_evidence_to_report(
    report: Report,
    submission: Optional[Submission] = None,
    attachment: Optional[SubmissionAttachment] = None,
    section: Optional[ReportSection] = None,
    citation_label: str = "",
    notes: str = "",
    user=None,
) -> ReportEvidenceLink:
    """
    Links a field Submission or Attachment to a Report and section.
    Enforces project scoping: cited submissions must belong to the same project.
    """
    if submission and submission.project_id != report.project_id:
        raise ValidationError("Cross-project integrity violation: Cited Submission does not belong to the Report project.")
    if attachment and attachment.project_id != report.project_id:
        raise ValidationError("Cross-project integrity violation: Cited Attachment does not belong to the Report project.")
    if section and section.report_id != report.id:
        raise ValidationError("Target section does not belong to the target Report.")

    auto_label = citation_label
    if not auto_label:
        seq = report.evidence_links.count() + 1
        auto_label = f"EVD-{seq:02d}"

    link = ReportEvidenceLink.objects.create(
        organization=report.organization,
        project=report.project,
        report=report,
        section=section,
        submission=submission,
        attachment=attachment,
        citation_label=auto_label,
        notes=notes,
        linked_by=user,
    )

    record_audit_event(
        action="reports.evidence_linked",
        target_type="ReportEvidenceLink",
        target_id=str(link.id),
        actor=user,
        organization=report.organization,
        project=report.project,
        metadata={
            "report_id": str(report.id),
            "submission_id": str(submission.id) if submission else None,
            "attachment_id": str(attachment.id) if attachment else None,
            "citation_label": auto_label,
        },
    )

    return link


def auto_populate_evidence_for_period(report: Report, user=None, limit: int = 10) -> int:
    """
    Scans verified field submissions for the report project and links them as evidence.
    """
    qs = Submission.objects.filter(
        project=report.project,
        status__in=[SubmissionStatus.APPROVED, SubmissionStatus.RECEIVED, SubmissionStatus.VALIDATING],
    )
    if report.reporting_period_start and report.reporting_period_end:
        qs = qs.filter(
            created_at__date__gte=report.reporting_period_start,
            created_at__date__lte=report.reporting_period_end,
        )

    linked_count = 0
    for sub in qs.order_by("-created_at")[:limit]:
        # Check if already linked
        if not report.evidence_links.filter(submission=sub).exists():
            link_evidence_to_report(
                report=report,
                submission=sub,
                citation_label=f"CIT-{sub.code}",
                notes=f"Auto-linked verified field telemetry for {sub.title}",
                user=user,
            )
            linked_count += 1

    return linked_count


def submit_report_for_review(report: Report, user, review_notes: str = "") -> Report:
    """
    Transitions report from draft to in_review.
    """
    if report.status not in (ReportStatus.DRAFT, ReportStatus.CHANGES_REQUESTED):
        raise ValidationError(f"Cannot submit report in '{report.status}' state for review.")

    if not report.sections.exists():
        raise ValidationError("Report must have at least one section before submission for review.")

    report.status = ReportStatus.IN_REVIEW
    report.save(update_fields=["status", "updated_at"])

    record_audit_event(
        action="reports.submitted_for_review",
        target_type="Report",
        target_id=str(report.id),
        actor=user,
        organization=report.organization,
        project=report.project,
        metadata={"reference_code": report.reference_code, "notes": review_notes},
    )
    return report


def request_report_changes(report: Report, reviewer, change_comments: str) -> Report:
    """
    Supervising reviewer requests revisions on a submitted report.
    Enforces separation of duties.
    """
    enforce_report_approval_separation_of_duties(
        user=reviewer,
        report=report,
        required_capability="reports.review",
    )
    if report.status != ReportStatus.IN_REVIEW:
        raise ValidationError(f"Cannot request changes on a report in '{report.status}' status.")

    report.status = ReportStatus.CHANGES_REQUESTED
    report.save(update_fields=["status", "updated_at"])

    record_audit_event(
        action="reports.changes_requested",
        target_type="Report",
        target_id=str(report.id),
        actor=reviewer,
        organization=report.organization,
        project=report.project,
        metadata={"reference_code": report.reference_code, "comments": change_comments},
    )
    return report


def approve_report(report: Report, reviewer, approval_notes: str = "") -> Report:
    """
    Supervising reviewer approves a report.
    Enforces separation of duties.
    """
    enforce_report_approval_separation_of_duties(
        user=reviewer,
        report=report,
        required_capability="reports.approve",
    )
    if report.status not in (ReportStatus.IN_REVIEW, ReportStatus.DRAFT):
        raise ValidationError(f"Cannot approve a report in '{report.status}' status.")

    report.status = ReportStatus.APPROVED
    report.approved_by = reviewer
    report.save(update_fields=["status", "approved_by", "updated_at"])

    record_audit_event(
        action="reports.approved",
        target_type="Report",
        target_id=str(report.id),
        actor=reviewer,
        organization=report.organization,
        project=report.project,
        metadata={"reference_code": report.reference_code, "notes": approval_notes},
    )
    return report


@transaction.atomic
def publish_report(report: Report, user, release_notes: str = "") -> Tuple[Report, GeneratedDocument, GeneratedDocument]:
    """
    Releases report to stakeholders:
    1. Enforces separation of duties (author cannot self-publish).
    2. Sets status = PUBLISHED, published_at = now, locked_at = now.
    3. Freezes ReportVersion with is_immutable = True and complete content_snapshot JSON.
    4. Generates both PDF and DOCX statutory export files with SHA-256 integrity digests.
    """
    enforce_report_approval_separation_of_duties(
        user=user,
        report=report,
        required_capability="reports.release",
    )

    now = timezone.now()
    report.status = ReportStatus.PUBLISHED
    report.published_at = now
    report.locked_at = now
    report.save(update_fields=["status", "published_at", "locked_at", "updated_at"])

    # Locate or create current active version
    v_obj = report.versions.filter(version_number=report.current_version_number).first()
    if not v_obj:
        v_obj = ReportVersion.objects.create(
            organization=report.organization,
            project=report.project,
            report=report,
            version_number=report.current_version_number,
            change_summary=release_notes or f"Official released statutory snapshot v{report.current_version_number}.0",
            created_by=user,
        )

    # 1. Compile immutable content_snapshot JSON
    snapshot_sections = [
        {
            "id": str(s.id),
            "section_key": s.section_key,
            "title": s.title,
            "order_index": s.order_index,
            "content_markdown": s.content_markdown,
            "structured_data": s.structured_data,
            "ai_assisted": s.ai_assisted,
        }
        for s in report.sections.all()
    ]
    snapshot_evidence = [
        {
            "id": str(e.id),
            "citation_label": e.citation_label,
            "submission_id": str(e.submission_id) if e.submission_id else None,
            "attachment_id": str(e.attachment_id) if e.attachment_id else None,
            "notes": e.notes,
        }
        for e in report.evidence_links.all()
    ]
    v_obj.content_snapshot = {
        "report_id": str(report.id),
        "reference_code": report.reference_code,
        "title": report.title,
        "report_type": report.report_type,
        "version_number": v_obj.version_number,
        "published_at": now.isoformat(),
        "prepared_by": report.prepared_by.full_name if report.prepared_by else "Project Engineer",
        "approved_by": report.approved_by.full_name if report.approved_by else user.full_name,
        "executive_summary": report.executive_summary,
        "sections": snapshot_sections,
        "evidence_links": snapshot_evidence,
    }
    v_obj.is_immutable = True
    v_obj.save(update_fields=["content_snapshot", "is_immutable", "updated_at"])

    # 2. Render statutory PDF and DOCX
    pdf_doc, _ = generate_report_document(report, v_obj, DocumentType.PDF, user)
    docx_doc, _ = generate_report_document(report, v_obj, DocumentType.DOCX, user)

    record_audit_event(
        action="reports.published",
        target_type="Report",
        target_id=str(report.id),
        actor=user,
        organization=report.organization,
        project=report.project,
        metadata={
            "reference_code": report.reference_code,
            "version_number": v_obj.version_number,
            "pdf_checksum": pdf_doc.checksum_sha256,
            "docx_checksum": docx_doc.checksum_sha256,
        },
    )

    return report, pdf_doc, docx_doc


@transaction.atomic
def bump_report_version(report: Report, user, change_summary: str) -> ReportVersion:
    """
    Creates a new editable version for an existing report, incrementing the version counter.
    Transitions status back to DRAFT for subsequent peer review.
    """
    if not change_summary:
        raise ValidationError("A change summary is required when bumping a report version.")

    report.current_version_number += 1
    report.status = ReportStatus.DRAFT
    report.locked_at = None
    report.save(update_fields=["current_version_number", "status", "locked_at", "updated_at"])

    new_version = ReportVersion.objects.create(
        organization=report.organization,
        project=report.project,
        report=report,
        version_number=report.current_version_number,
        change_summary=change_summary,
        is_immutable=False,
        created_by=user,
    )

    # Attach existing sections to the new version
    for sec in report.sections.all():
        sec.report_version = new_version
        sec.save(update_fields=["report_version", "updated_at"])

    record_audit_event(
        action="reports.version_bumped",
        target_type="ReportVersion",
        target_id=str(new_version.id),
        actor=user,
        organization=report.organization,
        project=report.project,
        metadata={
            "reference_code": report.reference_code,
            "new_version": new_version.version_number,
            "change_summary": change_summary,
        },
    )

    return new_version
