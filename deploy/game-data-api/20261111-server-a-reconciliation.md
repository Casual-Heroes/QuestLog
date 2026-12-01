# Server A reconciliation after Core r57 consumer review

Date: 2026-11-11. Source fixes and regression verification complete. Owner reload,
effective logging recheck, scope registration and live authenticated acceptance
remain separate. This file is not a full-AI activation receipt.

## Applied source changes

1. `app/corvus_gateway/registry.py`: backward-compatible `ms2` alias maps only
   to `mortal_shell_2`. Canonical game/hub authorization remains enforced.
2. `app/corvus_gateway/openapi_game_data.py`: independently deep-copy each
   operation's parameters before Core/legacy edits. Native domains, utilities,
   field pages, owned pages and progress advertise maximum 50; legacy records
   retain 250, legacy search retains 200 without an offset parameter.
3. `app/alfador_tracker/views.py`: split the shared IP admission key into public
   and authenticated lanes. Caps remain public/token 30/minute, authenticated
   180/minute, grant 120/minute and burst 20/second. Invalid credentials still
   consume their lane. No ownership, consent, enrollment or write gate changed.
4. Regression assertions cover both pagination generations, the alias's access
   checks, both directions of rate-bucket isolation and invalid-credential caps.
5. The utility test class now explicitly uses LocMemCache. The broad regression
   run uses a process-only in-memory cache override; never change production
   ownership/permissions or clear its cache to make tests pass.

Verification: **515 tests passed, zero skipped**, across Corvus, independent
Tracker, independent AI and Steam linking, including opt-in isolated local nginx
tests. Native Remnant II coverage invokes the site's actual fixed Node engine.
This is representative source regression coverage, not a numeric parity claim
for every possible calculation or a live private-data acceptance claim.
The first broad run had eight cache-isolation errors; the isolated rerun passed.
Existing `admin_tools.W001` remains unrelated.

## Current live state observed before owner reload

- Independent game-data manifest and OpenAPI return HTTP 200.
- Game-data manifest reports both read/analyze scopes **unregistered**.
- AI v1/v2 activity authority remains separate and unchanged.
- No new token/grant was issued or elevated, no binding repaired/transferred,
  and no service restarted by this reconciliation.
- The candidate remains uncommitted local source on
  `cleanup/production-reconcile-20261103`; the base commit is not this candidate.

## Owner deployment and verification

The changes above are Python only; they introduce no asset or database migration.
Existing all-game adapters additionally require their installed data and native
calculator dependencies. The fixed R2 runner and shared JS are present and were
exercised by the public-fixture regression, not copied to Core.

Owner runs:

```bash
sudo systemctl restart casualheroes
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/verify_tracker_logging.py --verify-active
```

Do not enable new scopes until the owner reload and effective logging receipt
pass. Then the previously implemented operator command can register the native
Desktop game-data read/non-saving-calculation scopes for the unchanged owner
pilot:

```bash
/srv/ch-webserver/chwebsiteprj/bin/python /srv/ch-webserver/manage.py manage_alfador_tracker allow-game-data --confirm-log-redaction
```

This registers future consent only. It does not elevate any existing grant,
enable AI research, create a Journey link, transfer enrollment or add writes.
Before and after registration verify the owner allowlist is exactly `[1]` and
existing grant scopes remain unchanged. Public discovery must show the two
registered scope flags. Desktop must request and obtain its own new consent.
The same-owner Corvus service client retains its existing independent scopes.

Core then performs its reviewed metadata-only `--live-manifests` checks using
its approved environment, never a key pasted in chat. Follow with disposable
or explicitly owned test cases for ownership/revocation, release consistency,
paging, representative calculator parity and stale/unavailable sources.
Do not infer success from a metadata GET or substitute a synthetic principal
for an authenticated production request.

## Desktop tracking error is separate

On `enrollment_required_for_this_device`, stop automatic gameplay retries and
show explicit reconnection/recovery, not a generic discovery-rate error. Honor
429 Retry-After and cache stable discovery rather than refetching every UI event.
Use the existing `recover_tracking` browser authorization and exact one-use
Journey recovery with the same resulting grant. Preserve save/character/slot
locks; do not create another Journey, auto-transfer, or revoke every connection.
The exact established workflow is documented in
`deploy/alfador-tracker/recovery-tracking-handoff-20261110.md`.

## Independent AI research is not implemented by these fixes

See `AI_RESEARCH_CONTRACT_PROPOSAL.md`. It proposes a separately consented,
versioned game-data/calculation lane plus exact selected-resource sessions.
The current AI v1/v2 scopes and Core r57 trusted Corvus consumer cannot confer
that authority. Core/Desktop must agree to the exact new contract and implement
compatible versions before registration, issuance or live AI tool exposure.
Do not borrow Corvus/Tracker credentials or turn the trusted host flag on as a
substitute. No new research permission has been registered here.
