from django.urls import path
from .views import DocumentDownloadView, DocumentListView, DocumentVerifyView

urlpatterns = [
    path("", DocumentListView.as_view(), name="document-list"),
    path("download/<uuid:document_id>/", DocumentDownloadView.as_view(), name="document-download"),
    path("verify/<str:sha256_hash>/", DocumentVerifyView.as_view(), name="document-verify"),
]
