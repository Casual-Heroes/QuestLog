"""Limit new-boundary input before CSRF/form parsing; private errors too."""
from .protocol import TrackerError, opaque
from .request_limits import FFXIV_WATCHLIST_SNAPSHOT_MAX, FFXIV_WATCHLIST_SNAPSHOT_PATH
from .views import private, failure


class TrackerBoundaryMiddleware:
    def __init__(self,get_response):self.get_response=get_response
    def __call__(self,request):
        bounded=(request.path.startswith('/api/v1/alfador-tracker/') or
                 request.path.startswith('/alfador-tracker/') or
                 request.path.startswith('/api/v1/alfador-ai/') or
                 request.path.startswith('/alfador-ai/'))
        if bounded:
            length=request.META.get('CONTENT_LENGTH','0') or '0'
            import re
            editor_write=request.method=='PUT' and re.fullmatch(r'/api/v1/alfador-tracker/me/builds/[A-Za-z0-9_-]{22,80}/save/',request.path)
            gameplay_events=request.method=='POST' and re.fullmatch(r'/api/v1/alfador-tracker/gameplay/journeys/[A-Za-z0-9_-]{22,80}/events/',request.path)
            limit = 65536 if editor_write else 16384 if gameplay_events else 8192
            if request.method == 'POST' and request.path == FFXIV_WATCHLIST_SNAPSHOT_PATH:
                limit = FFXIV_WATCHLIST_SNAPSHOT_MAX
            if (not str(length).isdigit() or int(length) > limit
                    or len(request.META.get('QUERY_STRING', '').encode()) > 4096):
                return failure(TrackerError('request_too_large',status=413),opaque())
        response=self.get_response(request)
        return private(response) if bounded else response
