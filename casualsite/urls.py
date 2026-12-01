"""
URL configuration for casualsite project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from app import views
from questlog_ffxiv_journeys.urls import tracker_urlpatterns


urlpatterns = [
    path('', include('questlog_handoff_reviews.views')),
    path('', include('questlog_dispatcher.views')),
    path('admin_tools/', include('admin_tools.urls')),
    path('admin/analytics', views.analytics_view, name='admin-analytics'),
    # Django admin disabled - not in use and causes template errors
    # path('admin/', admin.site.urls),
    path('', include('app.urls')),
    path('', include(tracker_urlpatterns)),
]
