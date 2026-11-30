from django.urls import path
from .views import (
    ReportDetailView,
    ReportEvidenceLinkView,
    ReportListCreateView,
    ReportPublishView,
    ReportRenderView,
    ReportReviewActionView,
    ReportTemplateDetailView,
    ReportTemplateListCreateView,
)

urlpatterns = [
    path("", ReportListCreateView.as_view(), name="report-list"),
    path("templates/", ReportTemplateListCreateView.as_view(), name="report-template-list"),
    path("templates/<uuid:template_id>/", ReportTemplateDetailView.as_view(), name="report-template-detail"),
    path("<uuid:report_id>/", ReportDetailView.as_view(), name="report-detail"),
    path("<uuid:report_id>/review/", ReportReviewActionView.as_view(), name="report-review-action"),
    path("<uuid:report_id>/publish/", ReportPublishView.as_view(), name="report-publish"),
    path("<uuid:report_id>/evidence/", ReportEvidenceLinkView.as_view(), name="report-evidence-link"),
    path("<uuid:report_id>/render/", ReportRenderView.as_view(), name="report-render"),
]
