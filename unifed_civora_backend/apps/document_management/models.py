"""
Document Management Models (Phase 8 — Report Generation and Document Management).
Tracks rendered statutory document artifacts (PDF, DOCX, ZIP dossiers),
SHA-256 integrity checksums, version linkage, and download auditing.
"""
import hashlib
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from common.models import ProjectScopedModel


class DocumentType(models.TextChoices):
    PDF = "pdf", "Portable Document Format (.pdf)"
    DOCX = "docx", "Microsoft Word Document (.docx)"
    ZIP_DOSSIER = "zip_dossier", "Statutory Dossier Archive (.zip)"


class GeneratedDocument(ProjectScopedModel):
    """
    Persisted record of an exported statutory report or document artifact.
    Guarantees tamper evidence with SHA-256 cryptographic digests.
    """

    report = models.ForeignKey(
        "reports.Report",
        on_delete=models.CASCADE,
        related_name="generated_documents",
        null=True,
        blank=True,
        db_index=True,
    )
    report_version = models.ForeignKey(
        "reports.ReportVersion",
        on_delete=models.CASCADE,
        related_name="generated_documents",
        null=True,
        blank=True,
        db_index=True,
    )
    document_type = models.CharField(
        max_length=20,
        choices=DocumentType.choices,
        default=DocumentType.PDF,
        db_index=True,
    )
    title = models.CharField(max_length=255)
    file_name = models.CharField(max_length=255)
    file_path = models.CharField(max_length=1024)
    file_size_bytes = models.PositiveIntegerField(default=0)
    mime_type = models.CharField(max_length=120, default="application/pdf")
    checksum_sha256 = models.CharField(max_length=64, db_index=True)
    watermark_text = models.CharField(max_length=255, blank=True, default="")
    page_count = models.PositiveIntegerField(default=1)
    download_count = models.PositiveIntegerField(default=0)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generated_documents",
    )
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "civora_generated_documents"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["organization", "project", "document_type"],
                name="idx_gen_doc_proj_type",
            ),
            models.Index(
                fields=["checksum_sha256"],
                name="idx_gen_doc_checksum",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.report_id and self.project_id:
            if self.report.project_id != self.project_id:
                raise ValidationError("GeneratedDocument project must match parent Report project.")
        if self.report_version_id and self.project_id:
            if self.report_version.project_id != self.project_id:
                raise ValidationError("GeneratedDocument project must match parent ReportVersion project.")

    def verify_integrity(self, file_bytes: bytes) -> bool:
        """Verifies binary contents against the recorded SHA-256 checksum."""
        hasher = hashlib.sha256(file_bytes)
        return hasher.hexdigest().lower() == self.checksum_sha256.lower()

    def record_download(self) -> None:
        """Atomically increments the download counter."""
        GeneratedDocument.objects.filter(id=self.id).update(
            download_count=models.F("download_count") + 1
        )
        self.refresh_from_db(fields=["download_count"])

    def __str__(self) -> str:
        return f"{self.title} [{self.document_type.upper()}] ({self.checksum_sha256[:12]}...)"
