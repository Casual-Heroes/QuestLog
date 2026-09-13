import unittest
from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory

from app.warden_observability_middleware import WardenObservabilityMiddleware


class WardenHttpCollectorTests(unittest.TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @patch("app.warden_observability_middleware.capture_request_event")
    def test_server_error_creates_passive_event(self, capture):
        middleware = WardenObservabilityMiddleware(lambda request: HttpResponse(status=500))
        response = middleware(self.factory.get("/safe-test"))
        self.assertEqual(response.status_code, 500)
        self.assertEqual(capture.call_count, 1)
        self.assertEqual(capture.call_args.kwargs["event_type"], "traffic.route.server-error")

    @patch("app.warden_observability_middleware.capture_request_event")
    @patch("app.warden_observability_middleware.time.monotonic", side_effect=(1.0, 4.0))
    def test_slow_request_uses_bucket_not_exact_timing(self, monotonic, capture):
        middleware = WardenObservabilityMiddleware(lambda request: HttpResponse(status=200))
        response = middleware(self.factory.get("/slow-test"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(capture.call_args.kwargs["event_type"], "operations.http.slow")
        self.assertEqual(capture.call_args.kwargs["attributes"]["duration_bucket"], "2s-5s")

    @patch("app.warden_observability_middleware.capture_request_event")
    def test_normal_request_creates_no_health_event(self, capture):
        middleware = WardenObservabilityMiddleware(lambda request: HttpResponse(status=200))
        middleware(self.factory.get("/healthy-test"))
        capture.assert_not_called()
