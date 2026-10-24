import os

from django.core.wsgi import get_wsgi_application


os.environ.setdefault(
    "DJANGO_SETTINGS_MODULE", "casualsite.settings_stream_arena"
)

application = get_wsgi_application()
