from django.urls import path

from .hub_views import survival_hub


landing_urlpatterns = [
    path("survival/", survival_hub, name="survival_hub"),
]
