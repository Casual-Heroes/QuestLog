"""Passive HTTP health collector for the disabled-by-default Warden pipeline."""

from __future__ import annotations

import os
import secrets
import time

from app.questlog_web.observability import capture_request_event


class WardenObservabilityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.slow_ms = max(250, int(os.environ.get("WARDEN_SLOW_REQUEST_MS", "2000")))
        try:
            requested_sample = int(
                os.environ.get("WARDEN_TRAFFIC_CAPTURE_PERCENT", "0")
            )
        except (TypeError, ValueError):
            requested_sample = 0
        self.traffic_sample_percent = max(0, min(requested_sample, 100))

    def __call__(self, request):
        started = time.monotonic()
        response = self.get_response(request)
        duration_ms = max(0, int((time.monotonic() - started) * 1_000))
        match = getattr(request, "resolver_match", None)
        route_name = str(getattr(match, "view_name", None) or "unresolved")[:160]
        if (
            self.traffic_sample_percent > 0
            and secrets.randbelow(100) < self.traffic_sample_percent
        ):
            capture_request_event(
                request,
                event_type="traffic.request.completed",
                outcome=self._status_outcome(int(response.status_code)),
                attributes={
                    "route_name": route_name,
                    "status_class": str(int(response.status_code) // 100) + "xx",
                    "duration_bucket": self._duration_bucket(duration_ms),
                    "sample_percent": self.traffic_sample_percent,
                },
                include_identifiers=False,
            )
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
        if duration_ms < 250:
            return "under-250ms"
        if duration_ms < 1_000:
            return "250ms-1s"
        if duration_ms < 2_000:
            return "1s-2s"
        if duration_ms < 5_000:
            return "2s-5s"
        if duration_ms < 15_000:
            return "5s-15s"
        if duration_ms < 60_000:
            return "15s-60s"
        return "60s-plus"

    @staticmethod
    def _status_outcome(status_code):
        if status_code < 400:
            return "success"
        if status_code < 500:
            return "failure"
        return "error"
