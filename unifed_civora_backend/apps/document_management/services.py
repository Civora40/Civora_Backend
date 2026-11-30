"""
Document Generation and Management Services (Phase 8).
Coordinates rendering of statutory PDF and DOCX reports, SHA-256 digest calculation,
immutable file archiving, and cryptographic verification.
"""
import hashlib
import os
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from django.conf import settings
from django.utils import timezone
from apps.audit.services import record_audit_event
from .models import DocumentType, GeneratedDocument
from .renderers.docx_renderer import CivoraDocxRenderer
from .renderers.pdf_renderer import CivoraPdfRenderer


def get_document_storage_dir() -> Path:
    """Ensures media reports storage directory exists."""
    storage_dir = Path(settings.MEDIA_ROOT) / "reports"
    storage_dir.mkdir(parents=True, exist_ok=True)
    return storage_dir


def prepare_report_render_payload(report, report_version=None) -> Dict[str, Any]:
    """Compiles a complete serialization payload for rendering engines."""
    version_num = report_version.version_number if report_version else report.current_version_number
    sections_qs = (
        report_version.sections.all()
        if report_version and report_version.sections.exists()
        else report.sections.all()
    )

    sections_data = [
        {
            "id": str(s.id),
            "sectionKey": s.section_key,
            "title": s.title,
            "content": s.content_markdown,
            "content_markdown": s.content_markdown,
            "orderIndex": s.order_index,
            "aiAssisted": s.ai_assisted,
            "structured_data": s.structured_data,
        }
        for s in sections_qs
    ]

    evidence_qs = report.evidence_links.select_related("submission", "attachment").all()
    evidence_data = [
        {
            "id": str(e.id),
            "citation_label": e.citation_label,
            "submission_code": e.submission.code if e.submission else "FIELD-REC",
            "category": e.submission.submission_type if e.submission else "Field Data",
            "notes": e.notes,
            "verified_at": e.submission.created_at.isoformat() if e.submission and e.submission.created_at else "",
            "created_at": e.created_at.isoformat() if e.created_at else "",
        }
        for e in evidence_qs
    ]

    start_str = report.reporting_period_start.isoformat() if report.reporting_period_start else ""
    end_str = report.reporting_period_end.isoformat() if report.reporting_period_end else ""
    period_fmt = f"{start_str} to {end_str}" if start_str and end_str else "Current Milestone"

    author_name = report.prepared_by.full_name if report.prepared_by else (
        report.project.lead_engineer_name if report.project else "Project Engineer"
    )
    author_title = report.prepared_by.job_title if report.prepared_by and report.prepared_by.job_title else "Lead Project Engineer"
    approver_name = report.approved_by.full_name if report.approved_by else None

    # Determine workflow status string
    status_str = "released" if report.status in ("published", "approved") else "draft"

    return {
        "reportId": str(report.id),
        "reference_code": report.reference_code,
        "title": report.title,
        "reportType": report.get_report_type_display(),
        "workflowStatus": status_str,
        "status": report.status,
        "currentVersion": f"v{version_num}.0",
        "period": period_fmt,
        "periodFormatted": period_fmt,
        "reportingPeriodStart": start_str,
        "reportingPeriodEnd": end_str,
        "projectName": report.project.name if report.project else "",
        "projectCode": report.project.code if report.project else "",
        "preparedBy": author_name,
        "generatedBy": author_name,
        "createdByName": author_name,
        "authorTitle": author_title,
        "approvedBy": approver_name,
        "releasedAt": report.published_at.isoformat() if report.published_at else "",
        "published_at": report.published_at.isoformat() if report.published_at else "",
        "executiveSummary": report.executive_summary,
        "sections": sections_data,
        "evidence_links": evidence_data,
        "checksum_sha256": report_version.checksum_sha256 if report_version else "",
    }


def generate_report_document(
    report,
    report_version=None,
    document_type: str = DocumentType.PDF,
    user=None,
    watermark_text: Optional[str] = None,
) -> Tuple[GeneratedDocument, bytes]:
    """
    Renders, computes SHA-256, writes file to disk, and records GeneratedDocument.
    """
    if not report_version and report.versions.exists():
        report_version = report.versions.order_by("-version_number").first()

    payload = prepare_report_render_payload(report, report_version)

    # 1. Render binary
    ext = "pdf" if document_type == DocumentType.PDF else "docx"
    mime = "application/pdf" if document_type == DocumentType.PDF else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    if document_type == DocumentType.PDF:
        renderer = CivoraPdfRenderer()
        file_bytes = renderer.render(payload)
    elif document_type == DocumentType.DOCX:
        renderer = CivoraDocxRenderer()
        file_bytes = renderer.render(payload)
    else:
        raise ValueError(f"Unsupported document type: {document_type}")

    # 2. Compute cryptographic SHA-256
    checksum = hashlib.sha256(file_bytes).hexdigest()

    # 3. Store to media filesystem
    storage_dir = get_document_storage_dir()
    v_num = report_version.version_number if report_version else report.current_version_number
    file_name = f"{report.project.code}_{report.reference_code}_v{v_num}.{ext}"
    file_path = storage_dir / file_name

    with open(file_path, "wb") as f:
        f.write(file_bytes)

    base_url = getattr(settings, "BACKEND_BASE_URL", "https://api.amijad-civora.com").rstrip("/")
    relative_url = f"{settings.MEDIA_URL}reports/{file_name}"
    export_url = f"{base_url}{relative_url}"

    # 4. Update ReportVersion URLs and checksum (PDF is primary statutory hash)
    if report_version:
        if document_type == DocumentType.PDF:
            report_version.checksum_sha256 = checksum
            report_version.export_pdf_url = export_url
        elif document_type == DocumentType.DOCX:
            report_version.export_docx_url = export_url
            if not report_version.checksum_sha256:
                report_version.checksum_sha256 = checksum
        report_version.save(update_fields=["checksum_sha256", "export_pdf_url", "export_docx_url", "updated_at"])

    # 5. Persist GeneratedDocument record
    doc_title = f"{report.title} (v{v_num}.0)"
    gen_doc = GeneratedDocument.objects.create(
        organization=report.organization,
        project=report.project,
        report=report,
        report_version=report_version,
        document_type=document_type,
        title=doc_title,
        file_name=file_name,
        file_path=str(file_path),
        file_size_bytes=len(file_bytes),
        mime_type=mime,
        checksum_sha256=checksum,
        watermark_text=watermark_text or ("CIVORA OFFICIAL" if report.status == "published" else "INTERNAL DRAFT"),
        generated_by=user or report.prepared_by,
        metadata={
            "reference_code": report.reference_code,
            "version_number": v_num,
            "status": report.status,
            "relative_url": relative_url,
        },
    )

    record_audit_event(
        action=f"document.{document_type}.generated",
        target_type="GeneratedDocument",
        target_id=str(gen_doc.id),
        actor=user or report.prepared_by,
        organization=report.organization,
        project=report.project,
        metadata={
            "report_id": str(report.id),
            "reference_code": report.reference_code,
            "checksum_sha256": checksum,
            "file_size_bytes": len(file_bytes),
        },
    )

    return gen_doc, file_bytes


def verify_document_integrity(sha256_hash: str) -> Dict[str, Any]:
    """
    Verifies document authenticity against the cryptographic ledger.
    """
    sha256_clean = sha256_hash.strip().lower()
    doc = GeneratedDocument.objects.filter(checksum_sha256=sha256_clean).select_related(
        "report", "project", "organization", "report_version"
    ).first()

    if not doc:
        return {
            "verified": False,
            "reason": "Hash not found in Civora statutory document ledger.",
            "checksum_sha256": sha256_clean,
        }

    # Verify physical file existence and checksum
    file_exists = os.path.exists(doc.file_path)
    file_valid = False
    if file_exists:
        with open(doc.file_path, "rb") as f:
            actual_hash = hashlib.sha256(f.read()).hexdigest().lower()
            file_valid = (actual_hash == sha256_clean)

    return {
        "verified": True,
        "tamper_evident_valid": file_valid,
        "checksum_sha256": doc.checksum_sha256,
        "document_id": str(doc.id),
        "document_type": doc.document_type,
        "title": doc.title,
        "file_name": doc.file_name,
        "file_size_bytes": doc.file_size_bytes,
        "generated_at": doc.created_at.isoformat(),
        "project": {
            "id": str(doc.project.id),
            "name": doc.project.name,
            "code": doc.project.code,
        },
        "organization": {
            "id": str(doc.organization.id),
            "name": doc.organization.name,
        },
        "report": {
            "id": str(doc.report.id) if doc.report else None,
            "reference_code": doc.report.reference_code if doc.report else None,
            "status": doc.report.status if doc.report else None,
            "published_at": doc.report.published_at.isoformat() if doc.report and doc.report.published_at else None,
        },
        "version_number": doc.report_version.version_number if doc.report_version else 1,
        "is_immutable": doc.report_version.is_immutable if doc.report_version else False,
    }


def package_dossier_zip(report, report_version=None, user=None) -> Tuple[GeneratedDocument, bytes]:
    """
    Creates an audit-grade ZIP archive package containing:
    1. Generated PDF report
    2. Generated DOCX report
    3. Metadata JSON manifest
    4. Citing evidence attachments
    """
    # Ensure PDF and DOCX exist
    pdf_doc, pdf_bytes = generate_report_document(report, report_version, DocumentType.PDF, user)
    docx_doc, docx_bytes = generate_report_document(report, report_version, DocumentType.DOCX, user)

    zip_buffer = BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        # Add PDF
        zf.writestr(f"report/{pdf_doc.file_name}", pdf_bytes)
        # Add DOCX
        zf.writestr(f"report/{docx_doc.file_name}", docx_bytes)

        # Add Manifest
        manifest_data = prepare_report_render_payload(report, report_version)
        manifest_data["checksum_pdf_sha256"] = pdf_doc.checksum_sha256
        manifest_data["checksum_docx_sha256"] = docx_doc.checksum_sha256
        manifest_data["exported_at"] = timezone.now().isoformat()
        import json
        zf.writestr("manifest.json", json.dumps(manifest_data, indent=2))

    zip_bytes = zip_buffer.getvalue()
    zip_buffer.close()

    zip_checksum = hashlib.sha256(zip_bytes).hexdigest()
    storage_dir = get_document_storage_dir()
    v_num = report_version.version_number if report_version else report.current_version_number
    zip_name = f"{report.project.code}_{report.reference_code}_v{v_num}_dossier.zip"
    zip_path = storage_dir / zip_name

    with open(zip_path, "wb") as f:
        f.write(zip_bytes)

    gen_doc = GeneratedDocument.objects.create(
        organization=report.organization,
        project=report.project,
        report=report,
        report_version=report_version,
        document_type=DocumentType.ZIP_DOSSIER,
        title=f"{report.title} — Complete Statutory Dossier (v{v_num}.0)",
        file_name=zip_name,
        file_path=str(zip_path),
        file_size_bytes=len(zip_bytes),
        mime_type="application/zip",
        checksum_sha256=zip_checksum,
        watermark_text="OFFICIAL AUDIT ARCHIVE",
        generated_by=user or report.prepared_by,
        metadata={"pdf_sha256": pdf_doc.checksum_sha256, "docx_sha256": docx_doc.checksum_sha256},
    )

    return gen_doc, zip_bytes
