from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.lfg.lfg_api_auth import APIAuthError, APIPrincipal

from .auth import CORVUS_READ_SCOPE
from .views import manifest


class CorvusGatewaySecurityTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.actor = SimpleNamespace(id=77, username="Ryven", display_name="Ryven")
        self.principal = APIPrincipal(
            key="client:test:actor:77",
            actor=self.actor,
            scopes=frozenset({CORVUS_READ_SCOPE}),
            client_key="test",
            is_token=True,
        )

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_manifest_requires_exact_corvus_scope(self, resolve):
        resolve.return_value = self.principal
        response = manifest(self.factory.get("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 200)
        resolve.assert_called_once()
        self.assertEqual(
            resolve.call_args.kwargs["required_scope"], CORVUS_READ_SCOPE,
        )

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_actor_override_is_rejected_before_authentication(self, resolve):
        request = self.factory.get(
            "/api/v1/corvus/manifest/",
            HTTP_X_QUESTLOG_ACTOR_USER="99",
        )
        response = manifest(request)
        self.assertEqual(response.status_code, 403)
        resolve.assert_not_called()

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_non_get_method_is_rejected(self, resolve):
        response = manifest(self.factory.post("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response["Allow"], "GET, HEAD")
        resolve.assert_not_called()

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_session_principal_cannot_use_service_gateway(self, resolve):
        resolve.return_value = APIPrincipal(
            key="user:77",
            actor=self.actor,
            scopes=frozenset({CORVUS_READ_SCOPE}),
            is_token=False,
        )
        response = manifest(self.factory.get("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 401)

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_broader_token_is_rejected(self, resolve):
        resolve.return_value = APIPrincipal(
            key="client:test:actor:77",
            actor=self.actor,
            scopes=frozenset({CORVUS_READ_SCOPE, "lfg:read"}),
            client_key="test",
            is_token=True,
        )
        response = manifest(self.factory.get("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 403)

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_auth_errors_are_structured(self, resolve):
        resolve.side_effect = APIAuthError("invalid_token", "invalid", 401)
        response = manifest(self.factory.get("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 401)
        self.assertJSONEqual(
            response.content,
            {"error": {"code": "invalid_token", "message": "invalid"}},
        )
