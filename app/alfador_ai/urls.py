from django.urls import path
from . import views
from . import research_views

urlpatterns = [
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
