"""Add the private launcher to complete, first-party HTML pages."""

import logging
import re

from django.template.loader import render_to_string
from django.utils.cache import add_never_cache_headers, patch_vary_headers
from sqlalchemy.exc import SQLAlchemyError

from .web_body import configured_owner, owner_admin

logger = logging.getLogger(__name__)
BODY_END = re.compile(rb'</body\s*>\s*(?:</html\s*>)?\s*\Z', re.IGNORECASE)
HTML_START = re.compile(rb'\s*(?:<!doctype\s+html\s*>\s*)?<html[\s>]', re.IGNORECASE)


class AlfadorLauncherMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (
            request.method != 'GET'
            or request.path_info.startswith(('/alfador/', '/api/', '/static/', '/media/'))
            or request.headers.get('Sec-Fetch-Dest') not in (None, 'document')
            or response.status_code != 200
            or response.streaming
            or response.get('Content-Type', '').split(';', 1)[0].strip().lower() != 'text/html'
            or response.has_header('Content-Encoding')
            or response.has_header('Content-Disposition')
            or configured_owner(request) is None
        ):
            return response

        body = response.content
        end = BODY_END.search(body)
        if end is None or not HTML_START.match(body):
            return response
        try:
            if owner_admin(request) is None:
                return response
            fragment = render_to_string('alfador_ai/web_launcher.html').encode(response.charset)
        except (SQLAlchemyError, ValueError, UnicodeError):
            logger.warning('Alfador launcher unavailable for an authenticated page')
            return response

        response.content = body[:end.start()] + fragment + body[end.start():]
        response.alfador_web_microphone = True
        for header in ('ETag', 'Last-Modified', 'Content-MD5'):
            response.headers.pop(header, None)
        if response.has_header('Content-Length'):
            response['Content-Length'] = str(len(response.content))
        patch_vary_headers(response, ('Cookie',))
        add_never_cache_headers(response)
        return response
