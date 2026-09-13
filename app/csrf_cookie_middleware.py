"""Migrate the old cross-subdomain CSRF cookie to host-only cookies."""

from django.conf import settings
from django.http import HttpResponseRedirect


_MIGRATION_COOKIE = 'questlog_host_csrf_v1'


class HostOnlyCsrfCookieMigrationMiddleware:
    """Clear the old domain-wide token before rendering a new HTML form.

    A cookie scoped to ``.casual-heroes.com`` could be replaced by another
    subdomain while a QuestLog form was open. Browsers do not reveal a
    cookie's domain to Django, so existing visitors receive one safe GET
    redirect that expires the domain cookie. The following request creates
    the normal host-only CSRF cookie.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        eligible_path = not request.path.startswith(('/api/', '/static/', '/media/'))
        html_navigation = 'text/html' in request.headers.get('Accept', 'text/html')
        should_migrate = (
            request.method == 'GET'
            and not request.COOKIES.get(_MIGRATION_COOKIE)
            and settings.CSRF_COOKIE_NAME in request.COOKIES
            and eligible_path
            and html_navigation
        )
        if should_migrate:
            response = HttpResponseRedirect(request.get_full_path())
            response.delete_cookie(
                settings.CSRF_COOKIE_NAME,
                path=settings.CSRF_COOKIE_PATH,
                domain=f'.{settings.BASE_DOMAIN}',
                samesite=settings.CSRF_COOKIE_SAMESITE,
            )
            self._mark_migrated(response)
            response['Cache-Control'] = 'no-store'
            return response

        response = self.get_response(request)
        if (
            request.method == 'GET'
            and not request.COOKIES.get(_MIGRATION_COOKIE)
            and settings.CSRF_COOKIE_NAME not in request.COOKIES
            and eligible_path
        ):
            self._mark_migrated(response)
        return response

    @staticmethod
    def _mark_migrated(response):
        response.set_cookie(
            _MIGRATION_COOKIE,
            '1',
            max_age=365 * 24 * 60 * 60,
            secure=settings.CSRF_COOKIE_SECURE,
            httponly=True,
            samesite=settings.CSRF_COOKIE_SAMESITE,
            path='/',
        )
