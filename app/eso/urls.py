from django.urls import path

from .application_views import (
    api_admin_eso_application_review,
    api_admin_eso_applications,
    api_eso_apply,
    eso_apply,
)
from .build_views import (
    api_eso_build_bookmark,
    api_eso_build_comment,
    api_eso_build_delete,
    api_eso_build_vote,
    eso_build_create,
    eso_build_detail,
    eso_build_edit,
    eso_builds_browse,
)
from .landing import eso_page
from .status import api_eso_server_status


status_urlpatterns = [
    path("api/eso/server-status/", api_eso_server_status, name="api_eso_server_status"),
]

site_urlpatterns = [
    path("eso/", eso_page, name="eso"),
    path("eso", eso_page),
    path("eso/builds/", eso_builds_browse, name="eso_builds"),
    path("eso/builds/create/", eso_build_create, name="eso_build_create"),
    path("eso/builds/<slug:slug>/", eso_build_detail, name="eso_build_detail"),
    path("eso/builds/<slug:slug>/edit/", eso_build_edit, name="eso_build_edit"),
    path("api/eso/builds/<int:build_id>/vote/", api_eso_build_vote, name="api_eso_build_vote"),
    path("api/eso/builds/<int:build_id>/comment/", api_eso_build_comment, name="api_eso_build_comment"),
    path("api/eso/builds/<int:build_id>/bookmark/", api_eso_build_bookmark, name="api_eso_build_bookmark"),
    path("api/eso/builds/<int:build_id>/delete/", api_eso_build_delete, name="api_eso_build_delete"),
    path("eso/apply/", eso_apply, name="eso_apply"),
    path("api/eso/apply/", api_eso_apply, name="api_eso_apply"),
    path("api/admin/eso/applications/", api_admin_eso_applications, name="api_admin_eso_applications"),
    path("api/admin/eso/applications/<int:app_id>/review/", api_admin_eso_application_review, name="api_admin_eso_application_review"),
]

questlog_urlpatterns = [
    path("eso/builds/", eso_builds_browse, name="questlog_web_eso_builds"),
    path("eso/builds/create/", eso_build_create, name="questlog_web_eso_build_create"),
    path("eso/builds/<slug:slug>/", eso_build_detail, name="questlog_web_eso_build_detail"),
    path("eso/builds/<slug:slug>/edit/", eso_build_edit, name="questlog_web_eso_build_edit"),
    path("api/eso/builds/<int:build_id>/vote/", api_eso_build_vote, name="questlog_web_api_eso_vote"),
    path("api/eso/builds/<int:build_id>/comment/", api_eso_build_comment, name="questlog_web_api_eso_comment"),
    path("api/eso/builds/<int:build_id>/bookmark/", api_eso_build_bookmark, name="questlog_web_api_eso_bookmark"),
]
