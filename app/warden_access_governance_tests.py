import os
import unittest
from unittest.mock import patch

from app.warden.schema import DDL

from app.warden import (
    AccessRequestState,
    WardenContractError,
    access_governance_enforced,
    access_requests_available,
    build_role_grant_proposal,
    create_access_request,
    validate_access_request_transition,
    webauthn_approvals_available,
)


class AccessGovernanceContractTests(unittest.TestCase):
    def _request(self, **overrides):
        values = {
            "requester_id": "human:14",
            "subject_id": "human:14",
            "entitlement": "contributor",
            "reason": "I want to write tested community guides.",
            "created_at": 1_000,
            "expires_at": 2_000,
        }
        values.update(overrides)
        return create_access_request(**values)[0]

    def test_features_default_off(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(access_requests_available())
            self.assertFalse(access_governance_enforced())
            self.assertFalse(webauthn_approvals_available())

    def test_environment_cannot_enable_missing_webauthn_verifier(self):
        with patch.dict(os.environ, {"WARDEN_WEBAUTHN_APPROVALS_AVAILABLE": "true"}):
            self.assertFalse(webauthn_approvals_available())

    def test_schema_has_database_enforced_open_request_key(self):
        schema = "\n".join(DDL)
        self.assertIn("warden_access_request_open_keys", schema)
        self.assertIn("PRIMARY KEY (subject_id, entitlement)", schema)

    def test_request_cannot_target_another_user(self):
        with self.assertRaisesRegex(WardenContractError, "another user"):
            self._request(subject_id="human:15")

    def test_only_reviewed_self_service_entitlements_are_allowed(self):
        self._request(entitlement="contributor")
        self._request(entitlement="guide-writer")
        with self.assertRaisesRegex(WardenContractError, "not available"):
            self._request(entitlement="administrator")

    def test_reason_is_represented_by_digest_in_contract(self):
        request = self._request()
        self.assertEqual(len(request.reason_digest), 64)
        self.assertFalse(hasattr(request, "reason"))

    def test_requester_cannot_review_own_request(self):
        with self.assertRaisesRegex(WardenContractError, "own access"):
            validate_access_request_transition(
                AccessRequestState.REQUESTED,
                AccessRequestState.UNDER_REVIEW,
                actor_id="human:14",
                requester_id="human:14",
            )

    def test_requester_can_withdraw_own_request(self):
        validate_access_request_transition(
            AccessRequestState.REQUESTED,
            AccessRequestState.WITHDRAWN,
            actor_id="human:14",
            requester_id="human:14",
        )

    def test_role_proposal_is_exactly_bound_to_request(self):
        request = self._request()
        proposal = build_role_grant_proposal(
            request, current_entitlements=("member",), created_at=1_100, expires_at=1_500,
        )
        self.assertEqual(proposal.action, "role.grant")
        self.assertEqual(proposal.target_id, "human:14:contributor")
        self.assertIn(request.request_id, proposal.evidence_ids)
        self.assertIn(request.digest, proposal.preconditions_json)

    def test_existing_entitlement_cannot_be_proposed(self):
        with self.assertRaisesRegex(WardenContractError, "already has"):
            build_role_grant_proposal(
                self._request(), current_entitlements=("contributor",),
                created_at=1_100, expires_at=1_500,
            )


if __name__ == "__main__":
    unittest.main()
