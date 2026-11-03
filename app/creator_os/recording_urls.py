from django.urls import path
from . import recording_views as views

urlpatterns = [
    path("creatoros/recording/", views.recording_page, name="creatoros_recording"),
    path("api/creatoros/recordings/", views.recording_collection, name="creatoros_recordings"),
    path("api/creatoros/recordings/media/", views.recording_media, name="creatoros_recording_media"),
    path("api/creatoros/recordings/<str:session_id>/", views.recording_detail, name="creatoros_recording_detail"),
    path("api/creatoros/recordings/<str:session_id>/actions/", views.recording_command, name="creatoros_recording_command"),
    path("api/creatoros/recordings/<str:session_id>/manage/", views.recording_manage, name="creatoros_recording_manage"),
    path("api/creatoros/recordings/<str:session_id>/export/<str:format>/", views.recording_export, name="creatoros_recording_export"),
    path("api/v1/creatoros/recordings/active/", views.capture_active, name="creatoros_capture_active"),
    path("api/v1/creatoros/recordings/<str:session_id>/actions/", views.capture_command, name="creatoros_capture_command"),
]
