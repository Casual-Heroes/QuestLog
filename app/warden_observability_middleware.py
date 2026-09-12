"""Passive HTTP health collector for the disabled-by-default Warden pipeline."""

from __future__ import annotations

import os
import time

from app.questlog_web.observability import capture_request_event


class WardenObservabilityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.slow_ms = max(250, int(os.environ.get("WARDEN_SLOW_REQUEST_MS", "2000")))

    def __call__(self, request):
        started = time.monotonic()
        response = self.get_response(request)
        duration_ms = max(0, int((time.monotonic() - started) * 1_000))
        match = getattr(request, "resolver_match", None)
        route_name = str(getattr(match, "view_name", None) or "unresolved")[:160]
        if int(response.status_code) >= 500:
            capture_request_event(
                request,
                event_type="traffic.route.server-error",
                outcome="error",
                reason_code="http-server-error",
                attributes={
                    "route_name": route_name,
                    "status_code": int(response.status_code),
                },
            )
        if duration_ms >= self.slow_ms:
            capture_request_event(
                request,
                event_type="operations.http.slow",
                outcome="unknown",
                reason_code="latency-threshold",
                attributes={
                    "route_name": route_name,
                    "duration_bucket": self._duration_bucket(duration_ms),
                },
            )
        return response

    @staticmethod
    def _duration_bucket(duration_ms):
        if duration_ms < 5_000:
            return "2s-5s"
        if duration_ms < 15_000:
            return "5s-15s"
        if duration_ms < 60_000:
            return "15s-60s"
        return "60s-plus"
