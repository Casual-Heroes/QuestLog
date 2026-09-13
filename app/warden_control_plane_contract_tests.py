import unittest

from app.warden import (
    AgentManifest,
    ApprovalAttestation,
    ExecutionAttempt,
    HumanDecision,
    Proposal,
    WardenContractError,
    build_execution_permit,
    chained_receipt_digest,
    validate_execution_attempt,
)


class WardenGuardrailContractTests(unittest.TestCase):
    def setUp(self):
        self.manifest = AgentManifest(
            agent_id="security-investigator",
            version="1.0.0",
            owner="questlog-security",
            purpose="Correlate security evidence and propose a response",
            capabilities=("events.read", "evidence.read", "proposals.create"),
            data_scopes=("security.events", "identity.authentication"),
            proposal_actions=("password_login.cooldown", "source.block"),
            tools=("event-search", "case-propose"),
        )
        self.proposal = Proposal.create(
            proposal_id="prop-001",
            manifest=self.manifest,
            action="password_login.cooldown",
            target_type="user",
            target_id="4821",
            parameters={"duration_minutes": 15},
            preconditions={"failed_attempts": 5, "window_minutes": 10},
            reason="Five failed password attempts within ten minutes",
            rollback="Cooldown expires without changing the account",
            evidence_ids=("event-1", "event-2"),
            created_at=1_000,
            expires_at=1_600,
        )

    def _approval(self, **overrides):
        values = {
            "approval_id": "approval-001",
            "proposal_id": self.proposal.proposal_id,
            "proposal_digest": self.proposal.digest,
            "decision": HumanDecision.APPROVE,
            "human_actor_id": "admin:1",
            "authentication_method": "webauthn-hardware",
            "credential_id": "credential-001",
            "verifier_receipt_id": "verification-001",
            "approved_at": 1_050,
            "expires_at": 1_350,
        }
        values.update(overrides)
        return ApprovalAttestation(**values)

    def _permit(self, approval=None):
        return build_execution_permit(
            self.proposal,
            approval or self._approval(),
            permit_id="permit-001",
            issued_at=1_100,
            expires_at=1_250,
        )

    def test_agent_manifest_is_deny_by_default(self):
        self.assertFalse(self.manifest.production_write_access)
        self.assertFalse(self.manifest.agent_to_agent_access)
        self.assertTrue(self.manifest.network_default_deny)
        self.assertTrue(self.manifest.human_approval_required)

    def test_manifest_rejects_production_write_access(self):
        with self.assertRaisesRegex(WardenContractError, "production write"):
            AgentManifest(
                agent_id="bad-agent",
                version="1.0.0",
                owner="security",
                purpose="Attempt an unsafe configuration",
                capabilities=("events.read",),
                data_scopes=("security.events",),
                production_write_access=True,
            )

    def test_manifest_rejects_wildcards_and_unknown_capabilities(self):
        with self.assertRaises(WardenContractError):
            AgentManifest(
                agent_id="bad-agent",
                version="1.0.0",
                owner="security",
                purpose="Attempt an unsafe configuration",
                capabilities=("production.execute",),
                data_scopes=("*",),
            )

    def test_agent_cannot_propose_an_action_outside_its_allowlist(self):
        with self.assertRaisesRegex(WardenContractError, "not allowlisted"):
            Proposal.create(
                proposal_id="prop-unsafe",
                manifest=self.manifest,
                action="account.delete",
                target_type="user",
                target_id="4821",
                parameters={},
                preconditions={},
                reason="Unsafe action",
                rollback="No rollback",
                evidence_ids=("event-1",),
                created_at=1_000,
                expires_at=1_600,
            )

    def test_proposal_digest_is_stable_for_mapping_order(self):
        first = Proposal.create(
            proposal_id="prop-stable",
            manifest=self.manifest,
            action="source.block",
            target_type="network_identity",
            target_id="net-1",
            parameters={"minutes": 15, "reason": "rate"},
            preconditions={"window": 10, "failures": 5},
            reason="Repeated failures",
            rollback="Block expires",
            evidence_ids=("event-1",),
            created_at=100,
            expires_at=200,
        )
        second = Proposal.create(
            proposal_id="prop-stable",
            manifest=self.manifest,
            action="source.block",
            target_type="network_identity",
            target_id="net-1",
            parameters={"reason": "rate", "minutes": 15},
            preconditions={"failures": 5, "window": 10},
            reason="Repeated failures",
            rollback="Block expires",
            evidence_ids=("event-1",),
            created_at=100,
            expires_at=200,
        )
        self.assertEqual(first.digest, second.digest)

    def test_changed_action_parameters_invalidate_approval(self):
        changed = Proposal.create(
            proposal_id=self.proposal.proposal_id,
            manifest=self.manifest,
            action=self.proposal.action,
            target_type=self.proposal.target_type,
            target_id=self.proposal.target_id,
            parameters={"duration_minutes": 30},
            preconditions={"failed_attempts": 5, "window_minutes": 10},
            reason=self.proposal.reason,
            rollback=self.proposal.rollback,
            evidence_ids=self.proposal.evidence_ids,
            created_at=self.proposal.created_at,
            expires_at=self.proposal.expires_at,
        )
        with self.assertRaisesRegex(WardenContractError, "exact proposal"):
            build_execution_permit(
                changed,
                self._approval(),
                permit_id="permit-002",
                issued_at=1_100,
                expires_at=1_250,
            )

    def test_rejection_cannot_create_execution_permit(self):
        with self.assertRaisesRegex(WardenContractError, "explicit human approval"):
            self._permit(self._approval(decision=HumanDecision.REJECT))

    def test_non_webauthn_approval_is_rejected(self):
        with self.assertRaisesRegex(WardenContractError, "WebAuthn"):
            self._approval(authentication_method="password")

    def test_expired_approval_cannot_create_execution_permit(self):
        with self.assertRaisesRegex(WardenContractError, "expired"):
            build_execution_permit(
                self.proposal,
                self._approval(expires_at=1_075),
                permit_id="permit-expired",
                issued_at=1_100,
                expires_at=1_125,
            )

    def test_exact_approved_action_can_reach_executor(self):
        permit = self._permit()
        attempt = ExecutionAttempt.create(
            executor_id="executor:production-actions",
            action=self.proposal.action,
            target_type=self.proposal.target_type,
            target_id=self.proposal.target_id,
            parameters={"duration_minutes": 15},
            preconditions={"window_minutes": 10, "failed_attempts": 5},
            attempted_at=1_150,
        )
        validate_execution_attempt(permit, attempt, permit_already_used=False)

    def test_agent_cannot_consume_execution_permit(self):
        permit = self._permit()
        attempt = ExecutionAttempt.create(
            executor_id="agent:security-investigator",
            action=self.proposal.action,
            target_type=self.proposal.target_type,
            target_id=self.proposal.target_id,
            parameters={"duration_minutes": 15},
            preconditions={"failed_attempts": 5, "window_minutes": 10},
            attempted_at=1_150,
        )
        with self.assertRaisesRegex(WardenContractError, "deterministic executor"):
            validate_execution_attempt(permit, attempt, permit_already_used=False)

    def test_permit_is_single_use(self):
        permit = self._permit()
        attempt = ExecutionAttempt.create(
            executor_id="executor:production-actions",
            action=self.proposal.action,
            target_type=self.proposal.target_type,
            target_id=self.proposal.target_id,
            parameters={"duration_minutes": 15},
            preconditions={"failed_attempts": 5, "window_minutes": 10},
            attempted_at=1_150,
        )
        with self.assertRaisesRegex(WardenContractError, "already been used"):
            validate_execution_attempt(permit, attempt, permit_already_used=True)

    def test_receipts_form_a_tamper_evident_chain(self):
        first = chained_receipt_digest(None, {"approval": "approval-001"})
        second = chained_receipt_digest(first, {"execution": "permit-001"})
        changed = chained_receipt_digest(first, {"execution": "permit-002"})
        self.assertNotEqual(first, second)
        self.assertNotEqual(second, changed)


if __name__ == "__main__":
    unittest.main()
