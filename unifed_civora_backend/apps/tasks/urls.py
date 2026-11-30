from django.urls import path
from .views import (
    TaskAssignView,
    TaskCompleteView,
    TaskDetailView,
    TaskEvidenceAttachView,
    TaskListCreateView,
)

urlpatterns = [
    path("", TaskListCreateView.as_view(), name="task-list"),
    path("<uuid:task_id>/", TaskDetailView.as_view(), name="task-detail"),
    path("<uuid:task_id>/complete/", TaskCompleteView.as_view(), name="task-complete"),
    path("<uuid:task_id>/evidence/", TaskEvidenceAttachView.as_view(), name="task-evidence-attach"),
    path("<uuid:task_id>/assign/", TaskAssignView.as_view(), name="task-assign"),
]
