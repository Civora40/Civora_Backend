from django.contrib import admin
from .models import GeneratedDocument


@admin.register(GeneratedDocument)
class GeneratedDocumentAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "document_type",
        "project",
        "file_size_bytes",
        "checksum_sha256",
        "download_count",
        "created_at",
    )
    list_filter = ("document_type", "created_at")
    search_fields = ("title", "checksum_sha256", "file_name")
    readonly_fields = ("checksum_sha256", "file_size_bytes", "created_at", "updated_at")
