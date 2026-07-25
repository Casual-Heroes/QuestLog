"""TEST-only strict CSP telemetry while legacy inline code is migrated."""

import re

from django.conf import settings


_JSON_SCRIPT_TAG = re.compile(
    rb'(<script\b(?=[^>]*\btype="application/json")'
    rb'(?=[^>]*\bid="[^"]+")(?![^>]*\bnonce=))',
    re.IGNORECASE,
)


def _add_nonce(policy, directive, nonce):
    """Add a request nonce to one existing source-list directive."""
    marker = f"{directive} "
    replacement = f"{directive} 'nonce-{nonce}' "
    return policy.replace(marker, replacement, 1)


class StrictCSPReportOnlyMiddleware:
    """Attach a non-blocking candidate policy to HTML responses in TEST."""

    header_name = 'Content-Security-Policy-Report-Only'

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        policy = getattr(settings, 'CSP_STRICT_REPORT_ONLY_POLICY', '')
        content_type = response.get('Content-Type', '').lower()
        nonce = getattr(request, '_csp_nonce', None)
        if (
            policy
            and content_type.startswith('text/html')
            and self.header_name not in response
        ):
            if nonce:
                policy = _add_nonce(policy, 'script-src', nonce)
                policy = _add_nonce(policy, 'style-src', nonce)
            response[self.header_name] = policy

        # Django's json_script filter safely serializes data but cannot receive
        # the request nonce. Add it only to those inert JSON data blocks so the
        # strict candidate policy does not report them as executable scripts.
        if (
            nonce
            and content_type.startswith('text/html')
            and not getattr(response, 'streaming', False)
            and response.content
        ):
            nonce_attr = f' nonce="{nonce}"'.encode('ascii')
            content, replacements = _JSON_SCRIPT_TAG.subn(
                lambda match: match.group(1) + nonce_attr,
                response.content,
            )
            if replacements:
                response.content = content
                if response.has_header('Content-Length'):
                    response['Content-Length'] = str(len(content))
        return response
