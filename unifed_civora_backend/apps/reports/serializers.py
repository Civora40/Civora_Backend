"""
DRF Serializers for Reporting Engine (Phase 8).
Supports full bidirectional serialization for Report Templates, Reports,
Sections, Versions, Evidence Links, and Export Requests.
"""
from rest_framework import serializers
from .models import (
    Report,
    ReportEvidenceLink,
    ReportSection,
    ReportStatus,
    ReportTemplate,
    ReportType,
    ReportVersion,
)


class ReportTemplateSerializer(serializers.ModelSerializer):
    sectionsCount = serializers.SerializerMethodField()
    category = serializers.CharField(source="report_type", read_only=True)

    class Meta:
        model = ReportTemplate
        fields = [
            "id",
            "name",
            "code",
            "report_type",
            "category",
            "description",
            "schema_definition",
            "default_sections",
            "sectionsCount",
            "is_system_default",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_sectionsCount(self, obj) -> int:
        return len(obj.default_sections or [])


class ReportSectionSerializer(serializers.ModelSerializer):
    sectionKey = serializers.CharField(source="section_key", required=False)
    content = serializers.CharField(source="content_markdown", required=False, allow_blank=True)
    aiAssisted = serializers.BooleanField(source="ai_assisted", required=False)
    orderIndex = serializers.IntegerField(source="order_index", required=False)

    class Meta:
        model = ReportSection
        fields = [
            "id",
            "sectionKey",
            "title",
            "orderIndex",
            "content",
            "content_markdown",
            "structured_data",
            "aiAssisted",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class ReportEvidenceLinkSerializer(serializers.ModelSerializer):
    citationLabel = serializers.CharField(source="citation_label", required=False)
    submissionCode = serializers.CharField(source="submission.code", read_only=True)
    submissionTitle = serializers.CharField(source="submission.title", read_only=True)
    submissionType = serializers.CharField(source="submission.submission_type", read_only=True)

    class Meta:
        model = ReportEvidenceLink
        fields = [
            "id",
            "report",
            "section",
            "submission",
            "submissionCode",
            "submissionTitle",
            "submissionType",
            "attachment",
            "citationLabel",
            "notes",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class ReportVersionSerializer(serializers.ModelSerializer):
    versionNumber = serializers.SerializerMethodField()
    createdByName = serializers.CharField(source="created_by.full_name", read_only=True)
    changeSummary = serializers.CharField(source="change_summary", read_only=True)
    isImmutable = serializers.BooleanField(source="is_immutable", read_only=True)
    exportPdfUrl = serializers.CharField(source="export_pdf_url", read_only=True)
    exportDocxUrl = serializers.CharField(source="export_docx_url", read_only=True)
    checksumSha256 = serializers.CharField(source="checksum_sha256", read_only=True)

    class Meta:
        model = ReportVersion
        fields = [
            "id",
            "versionNumber",
            "changeSummary",
            "content_snapshot",
            "exportPdfUrl",
            "exportDocxUrl",
            "checksumSha256",
            "isImmutable",
            "createdByName",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def get_versionNumber(self, obj) -> str:
        return f"v{obj.version_number}.0"


class ReportSerializer(serializers.ModelSerializer):
    projectId = serializers.UUIDField(source="project_id", read_only=True)
    projectName = serializers.CharField(source="project.name", read_only=True)
    projectCode = serializers.CharField(source="project.code", read_only=True)
    reportNumber = serializers.CharField(source="reference_code", read_only=True)
    reportType = serializers.CharField(source="get_report_type_display", read_only=True)
    workflowStatus = serializers.CharField(source="status", read_only=True)
    currentVersion = serializers.SerializerMethodField()
    createdByName = serializers.CharField(source="prepared_by.full_name", read_only=True)
    approvedByName = serializers.CharField(source="approved_by.full_name", read_only=True)
    periodFormatted = serializers.SerializerMethodField()
    sections = ReportSectionSerializer(many=True, read_only=True)
    versions = ReportVersionSerializer(many=True, read_only=True)
    evidenceLinks = ReportEvidenceLinkSerializer(source="evidence_links", many=True, read_only=True)
    sourceSubmissionsCount = serializers.SerializerMethodField()
    linkedEvidenceCount = serializers.SerializerMethodField()

    class Meta:
        model = Report
        fields = [
            "id",
            "reportNumber",
            "reference_code",
            "projectId",
            "projectName",
            "projectCode",
            "title",
            "reportType",
            "report_type",
            "status",
            "workflowStatus",
            "currentVersion",
            "reporting_period_start",
            "reporting_period_end",
            "periodFormatted",
            "executive_summary",
            "metrics_snapshot",
            "createdByName",
            "approvedByName",
            "published_at",
            "locked_at",
            "sourceSubmissionsCount",
            "linkedEvidenceCount",
            "sections",
            "versions",
            "evidenceLinks",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_currentVersion(self, obj) -> str:
        return f"v{obj.current_version_number}.0"

    def get_periodFormatted(self, obj) -> str:
        start_str = obj.reporting_period_start.isoformat() if obj.reporting_period_start else ""
        end_str = obj.reporting_period_end.isoformat() if obj.reporting_period_end else ""
        return f"{start_str} to {end_str}" if start_str and end_str else "Ongoing Project Milestone"

    def get_sourceSubmissionsCount(self, obj) -> int:
        return obj.evidence_links.count()

    def get_linkedEvidenceCount(self, obj) -> int:
        return obj.evidence_links.count()


class ReportCreateSerializer(serializers.Serializer):
    projectId = serializers.UUIDField(required=True)
    templateId = serializers.UUIDField(required=False, allow_null=True)
    title = serializers.CharField(max_length=255, required=False)
    reportType = serializers.ChoiceField(choices=ReportType.choices, default=ReportType.WEEKLY_PROGRESS)
    reportingPeriodStart = serializers.DateField(required=False, allow_null=True)
    reportingPeriodEnd = serializers.DateField(required=False, allow_null=True)
    executiveSummary = serializers.CharField(required=False, allow_blank=True)
    sections = serializers.ListField(child=serializers.DictField(), required=False)


class ReportReviewActionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["submit", "approve", "request_changes"])
    comments = serializers.CharField(required=False, allow_blank=True)


class ReportEvidenceLinkCreateSerializer(serializers.Serializer):
    submissionId = serializers.UUIDField(required=False, allow_null=True)
    attachmentId = serializers.UUIDField(required=False, allow_null=True)
    sectionId = serializers.UUIDField(required=False, allow_null=True)
    citationLabel = serializers.CharField(max_length=160, required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)


class ReportRenderRequestSerializer(serializers.Serializer):
    format = serializers.ChoiceField(choices=["pdf", "docx", "zip"], default="pdf")
    watermark = serializers.CharField(required=False, allow_blank=True)
