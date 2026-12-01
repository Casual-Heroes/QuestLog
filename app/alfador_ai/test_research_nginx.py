"""Candidate research nginx mTLS boundary with ephemeral certificates only."""
from django.test import SimpleTestCase
from .test_activity_transport import ActivityTransportTests


class ResearchNginxTests(SimpleTestCase):
    transport_source = 'research.nginx.conf'
    transport_upstream = 'http://unix:/run/questlog-ai-research/research.sock'
    control_upstream = 'http://unix:/run/questlog-ai-research-control/control.sock'
    transport_route = '/api/v1/alfador-ai/research/execute/'
    test_real_nginx_certificate_boundary_and_header_stripping = (
        ActivityTransportTests.test_real_nginx_certificate_boundary_and_header_stripping)
