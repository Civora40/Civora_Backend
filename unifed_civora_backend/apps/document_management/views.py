"""
HTTP Views for Document Management (Phase 8).
Provides secure binary streaming, document verification, and on-demand export generation.
"""
import os
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from apps.access_control.models import SystemRoleSlug
from apps.access_control.permissions import IsTenantMember
from apps.audit.services import record_audit_event
from apps.projects.selectors import get_authorized_projects_for_user
from common.responses import api_success
from .models import DocumentType, GeneratedDocument
from .services import (
    generate_report_document,
    package_dossier_zip,
    verify_document_integrity,
)


def serialize_generated_document(doc: GeneratedDocument) -> dict:
    return {
        "id": str(doc.id),
        "reportId": str(doc.report_id) if doc.report_id else None,
        "title": doc.title,
        "documentType": doc.document_type,
        "fileName": doc.file_name,
        "fileSizeBytes": doc.file_size_bytes,
        "mimeType": doc.mime_type,
        "checksumSha256": doc.checksum_sha256,
        "watermarkText": doc.watermark_text,
        "downloadCount": doc.download_count,
        "downloadUrl": f"/api/v1/documents/download/{doc.id}/",
        "createdAt": doc.created_at.isoformat(),
    }


class DocumentDownloadView(APIView):
    """GET /api/v1/documents/download/<uuid:document_id>/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Documents"], summary="Download a generated statutory document with integrity headers")
    def get(self, request, document_id):
        # Admin or project member
        if request.user.is_platform_admin and not request.headers.get("X-Organization-ID"):
            doc = get_object_or_404(
                GeneratedDocument.objects.select_related("report", "project", "organization"),
                id=document_id,
            )
        else:
            authorized_projects = get_authorized_projects_for_user(
                user=request.user,
                organization_id=request.organization.id,
            )
            doc = get_object_or_404(
                GeneratedDocument.objects.filter(
                    organization=request.organization,
                    project__in=authorized_projects,
                ).select_related("report", "project", "organization"),
                id=document_id,
            )

        # Stakeholder privacy check: unreleased drafts cannot be downloaded
        membership = getattr(request, "organization_membership", None)
        if (
            membership
            and membership.role.slug == SystemRoleSlug.READ_ONLY_STAKEHOLDER
            and not request.user.is_platform_admin
        ):
            if doc.report and doc.report.status not in ("published", "approved"):
                record_audit_event(
                    action="rbac.permission_denied",
                    target_type="GeneratedDocument",
                    target_id=str(doc.id),
                    actor=request.user,
                    organization=doc.organization,
                    project=doc.project,
                    metadata={"reason": "stakeholder_draft_download_attempt"},
                )
                raise PermissionDenied("Stakeholders cannot download unreleased draft documents.")

        if not os.path.exists(doc.file_path):
            raise Http404("Document binary file not found on disk storage.")

        # Record download event and update counter
        doc.record_download()
        record_audit_event(
            action="document.downloaded",
            target_type="GeneratedDocument",
            target_id=str(doc.id),
            actor=request.user,
            organization=doc.organization,
            project=doc.project,
            metadata={
                "file_name": doc.file_name,
                "checksum_sha256": doc.checksum_sha256,
                "download_count": doc.download_count,
            },
        )

        response = FileResponse(open(doc.file_path, "rb"), content_type=doc.mime_type)
        response["Content-Disposition"] = f'attachment; filename="{doc.file_name}"'
        response["X-Checksum-SHA256"] = doc.checksum_sha256
        response["Cache-Control"] = "private, no-cache, no-store, must-revalidate"
        return response


class DocumentVerifyView(APIView):
    """GET /api/v1/documents/verify/<str:sha256_hash>/"""

    permission_classes = [AllowAny]

    @extend_schema(tags=["Documents"], summary="Verify authenticity and tamper-evidence of a document by SHA-256")
    def get(self, request, sha256_hash):
        result = verify_document_integrity(sha256_hash)
        if not result.get("verified"):
            return api_success(
                data=result,
                message="Document not found or invalid hash.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        return api_success(data=result, message="Cryptographic document verification successful.")


class DocumentListView(APIView):
    """GET /api/v1/documents/"""

    permission_classes = [IsTenantMember]

    @extend_schema(tags=["Documents"], summary="List generated documents for authorized projects")
    def get(self, request):
        if request.user.is_platform_admin and not request.headers.get("X-Organization-ID"):
            qs = GeneratedDocument.objects.all()
        else:
            authorized_projects = get_authorized_projects_for_user(
                user=request.user,
                organization_id=request.organization.id,
            )
            qs = GeneratedDocument.objects.filter(
                organization=request.organization,
                project__in=authorized_projects,
            )

        report_id = request.query_params.get("reportId")
        if report_id:
            qs = qs.filter(report_id=report_id)

        doc_type = request.query_params.get("type")
        if doc_type:
            qs = qs.filter(document_type=doc_type)

        data = [serialize_generated_document(d) for d in qs[:50]]
        return api_success(data={"documents": data})
