# Warden private staging activation

This procedure does not authorize production activation. Use a distinct staging
service, database, hostname, secrets directory, and owner session.

## Required isolation

1. Confirm the service points to a staging database. Do not continue if the
   database name, host, or credentials match production.
2. Use a staging-only HTTPS hostname and set its exact origin and RP ID.
3. Keep all agent availability flags false. Keep role execution false.
4. Deny public access to the staging Operations Center at the network layer.
5. Back up the staging database before installing or upgrading the schema.

## Secret preparation

Run `prepare_warden_staging_secrets` with two new absolute paths in a protected
staging secrets directory and the exact confirmation `PRIVATE-STAGING`. The
command refuses to overwrite files and creates them with mode 0600. It prints
the signing-key path and bootstrap-code hash, but never prints the bootstrap
code.

Configure these values only in the private staging service:

```text
WARDEN_WEBAUTHN_APPROVALS_AVAILABLE=true
WARDEN_APPROVAL_RP_ID=staging.example.com
WARDEN_APPROVAL_ORIGIN=https://staging.example.com
WARDEN_RECEIPT_SIGNING_KEY_FILE=/protected/staging/warden-receipts.pem
WARDEN_WEBAUTHN_BOOTSTRAP_CODE_HASH=<sha256 from preparation command>
WARDEN_ROLE_EXECUTION_AVAILABLE=false
WARDEN_USER_AGENTS_AVAILABLE=false
```

Do not configure an AI provider key for this phase.

## Controlled activation

1. Run `ensure_warden_schema` against the verified staging database.
2. Restart only the private staging web service.
3. Sign in as the designated owner and register the first passkey with the
   protected one-time bootstrap code.
4. Delete the bootstrap-code file after successful registration.
5. Use the first passkey to authorize registration of a second passkey.
6. Confirm the interface reports two active credentials.
7. Test exact-proposal approval, replay rejection, origin rejection, expired
   challenges, and signature-counter handling without enabling execution.
8. Test revocation using an existing passkey and confirm the last active
   passkey cannot be revoked.
9. Export and verify a signed approval receipt using the stored public key.

## Recovery exercise

Use `recover_warden_owner_passkeys` only after both passkeys are unavailable.
It requires an owner ID, a recovery ticket, a new one-time bootstrap hash, and
the exact confirmation phrase. It revokes all active credentials and writes an
append-only incident record. It does not edit environment settings or expose a
web recovery bypass. A separate operator must configure the new hash and the
owner must register two new passkeys.

## Stop conditions

Stop if any production endpoint, database, secret, session, or hostname is in
scope. Stop if a test changes a role or entitlement. Stop if any agent flag is
true. Preserve logs and review unexpected behavior before continuing.

Use `app/docs/questlog_staging_warden_operations.md` for the complete
installation, promotion, rollback, troubleshooting, and customer-support
procedures.
