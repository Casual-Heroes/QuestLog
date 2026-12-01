from django.urls import path
from questlog_ffxiv_journeys import collections_views
from . import views
from . import research_views
from . import web_body
from . import reminders
from . import gmail_views, calendar_sync

urlpatterns = [
    path('api/v1/alfador-ai/ffxiv/collections/selection/', collections_views.core_selection,
         name='alfador_core_ffxiv_collection_selection'),
    path('api/v1/alfador-ai/ffxiv/collections/lookup/', collections_views.core_lookup,
         name='alfador_core_ffxiv_collection'),
    path('alfador/gmail/', gmail_views.manage, name='alfador_gmail_manage'),
    path('alfador/gmail/callback/', gmail_views.callback, name='alfador_gmail_callback'),
    path('alfador/calendar/', gmail_views.manage, {'calendar': True}, name='alfador_calendar_manage'),
    path('alfador/calendar/callback/', gmail_views.callback, {'calendar': True}, name='alfador_calendar_callback'),
    path('alfador/calendar/choose/', calendar_sync.choose, name='alfador_calendar_choose'),
    path('alfador/', web_body.page, name='alfador_web'),
    path('alfador/settings/', web_body.settings_page, name='alfador_web_settings'),
    path('alfador/dock/', web_body.dock, name='alfador_web_dock'),
    path('alfador/character/', web_body.character, name='alfador_web_character'),
    path('alfador/manifest.webmanifest', web_body.manifest, name='alfador_web_manifest'),
    path('alfador/session/', web_body.session, name='alfador_web_session'),
    path('alfador/voice-consent/', web_body.consent, name='alfador_web_consent'),
    path('alfador/events/', web_body.events, name='alfador_web_events'),
    path('alfador/history/', web_body.history, name='alfador_web_history'),
    path('alfador/reminders/', web_body.reminder_panel, name='alfador_web_reminders'),
    path('alfador/reminders/timing/', web_body.reminder_timing, name='alfador_reminder_timing'),
    path('api/v1/alfador-ai/reminders/', reminders.core_api, name='alfador_reminder_core'),
    path('alfador/handoffs/ffxiv/', web_body.ffxiv_handoff, name='alfador_web_ffxiv_handoff'),
    path('api/v1/alfador-ai/ffxiv-handoff/', web_body.ffxiv_handoff_core,
         name='alfador_core_ffxiv_handoff'),
    path('alfador/input/', web_body.submit, name='alfador_web_input'),
    path('alfador/audio/<str:response_id>/', web_body.audio, name='alfador_web_audio'),
    path('api/v1/alfador-ai/research/manifest/', research_views.manifest, name='alfador_ai_research_broker_manifest'),
    path('api/v1/alfador-ai/research/openapi/', research_views.openapi, name='alfador_ai_research_broker_openapi'),
    path('alfador-ai/research/<str:session_id>/', research_views.review, name='alfador_ai_research_review'),
    path('api/v1/alfador-ai/research/<str:operation>/', research_views.public_deny, name='alfador_ai_research_public_deny'),
    path('api/v1/alfador-ai/research-authorization-manifest/', views.research_manifest, name='alfador_ai_research_manifest'),
    path('api/v1/alfador-ai/research-authorization-openapi/', views.research_openapi, name='alfador_ai_research_openapi'),
    path('api/v1/alfador-ai/activity-manifest/', views.activity_manifest, name='alfador_ai_activity_manifest'),
    path('api/v1/alfador-ai/steam-activity/', views.introspect_public, name='alfador_ai_activity_public_deny'),
    path('api/v1/alfador-ai/manifest/', views.manifest, name='alfador_ai_manifest'),
    path('api/v1/alfador-ai/openapi/', views.openapi, name='alfador_ai_openapi'),
    path('api/v1/alfador-ai/authorize-request/', views.authorize_request, name='alfador_ai_begin'),
    path('api/v1/alfador-ai/token/', views.token, name='alfador_ai_token'),
    path('api/v1/alfador-ai/revoke/', views.revoke, name='alfador_ai_revoke'),
    path('api/v1/alfador-ai/introspect/', views.introspect_public, name='alfador_ai_introspect_deny'),
    path('alfador-ai/authorize/', views.authorize, name='alfador_ai_consent'),
    path('alfador-ai/connections/', views.connections, name='alfador_ai_connections'),
]
