from django.urls import path
from .views import (
    PerformanceAssessmentsListView,
    PerformanceExceptionsView,
    PerformanceOverviewSummaryView,
    ReportingPolicyView,
)

urlpatterns = [
    path("assessments/", PerformanceAssessmentsListView.as_view(), name="performance-assessments"),
    path("policy/", ReportingPolicyView.as_view(), name="performance-policy"),
    path("exceptions/", PerformanceExceptionsView.as_view(), name="performance-exceptions"),
    path("summary/", PerformanceOverviewSummaryView.as_view(), name="performance-summary"),
]
