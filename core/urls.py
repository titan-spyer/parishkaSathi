from django.urls import path

from . import admin_views, views

app_name = "core"

urlpatterns = [
    # Student-facing read-only routes (GET only)
    path("", views.landing, name="landing"),
    path("notes/", views.notes_library, name="notes"),
    path("mock-tests/", views.mock_tests_list, name="mock_tests"),
    path("mock-tests/<str:file_id>/", views.mock_test_runner, name="mock_test_runner"),
    # Protected Admin Console (signed HttpOnly cookie + CSRF + rate-limited login)
    path("portal/", admin_views.admin_portal, name="admin_portal"),
    path("portal/login/", admin_views.admin_login, name="admin_login"),
    path("portal/logout/", admin_views.admin_logout, name="admin_logout"),
    path("portal/format-guide/", admin_views.admin_format_guide, name="format_guide"),
    path("portal/upload/", admin_views.admin_upload, name="admin_upload"),
    path("portal/rename/", admin_views.admin_rename_file, name="admin_rename_file"),
    path("portal/replace/", admin_views.admin_replace_file, name="admin_replace_file"),
    path("portal/create-folder/", admin_views.admin_create_folder, name="admin_create_folder"),
    path("portal/delete/", admin_views.admin_delete_file, name="admin_delete_file"),
    path("portal/refresh/", admin_views.admin_refresh_cache, name="admin_refresh"),
]
