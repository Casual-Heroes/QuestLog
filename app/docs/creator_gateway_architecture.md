# QuestLog Cloud Platform and Creator Gateway

Status: foundation contract implemented; production integration pending
Architecture owner: QuestLog platform
Last revised: 2026-09-28

## Product boundary

QuestLog is the authority for creator identity, subscription entitlements,
Hero Points, capability policy, ticket signing, settlement, and audit history.
QuestLink is the authority for local runtime admission and execution. The edge
relay is an untrusted delivery accelerator: it may carry an already-signed
ticket, but it cannot create an action, charge a viewer, or declare success.

An AI model is never authorized to inspect arbitrary process memory or inject
arbitrary runtime code. It may propose one catalog capability plus bounded
parameters. Deterministic policy code validates the proposal against the
creator's tier, catalog version, game/build/adapter allowlist, cooldowns,
session limits, and safety policy before QuestLog signs a ticket. QuestLink
validates those constraints again locally.

## Deployed-stack decision

The current product is Django, SQLAlchemy, MySQL, server-rendered Tailwind, and
the QuestLink HTTP ticket/receipt protocol. Replacing those authorities with a
greenfield Next.js and Prisma application would create split identity,
billing, and settlement state. Therefore:

- the existing Django application remains the control plane and creator UI;
- additive MySQL tables hold gateway-specific state;
- a small Node/TypeScript service supplies low-latency WebSocket delivery;
- QuestLink's existing signed tickets and receipts remain the execution
  protocol;
- a future frontend rewrite can consume the same APIs without owning business
  state.

## Trust and event flow

```text
Twitch / Kick / Fourthwall webhooks       YouTube streamList
                 |                               |
                 +---- signature/OAuth proof ----+
                                  |
                      deterministic event ID
                                  |
                    normalized event ledger
                                  |
                tier + rule + cooldown admission
                                  |
            optional bounded AI catalog proposal
                                  |
                   HP reservation / signed ticket
                                  |
                    stateless WebSocket relay
                                  |
         QuestLink local build + adapter + safety checks
                                  |
                     signed execution receipt
                                  |
              settle or refund, then Meld overlay
```

The overlay is receipt-gated. A relay ACK, an AI approval, or a ticket delivery
is never evidence that a game changed.

## Subscription entitlements

| Tier | Price | Server-side entitlement |
| --- | ---: | --- |
| Community | $0 | Static alerts, manual canned triggers, text-only commands |
| Creator Pro | $19/month | Versioned verified catalog packs, multi-canvas output, audio routing, theme overrides |
| AI Agent | $49/month | Bounded catalog proposals, generative HUD, cross-platform contribution aggregation, priority relay class |

The label “Autonomous AI Agent” describes orchestration, not unrestricted
machine control. Paid status never bypasses a creator deny rule, game/build
allowlist, emergency stop, or local adapter validation.

Stripe webhook processing is idempotent by Stripe event ID. Checkout
completion records a pending subscription but does not grant a paid tier;
`customer.subscription.updated` supplies the authoritative price and status.
Any status outside `active` or `trialing`, and every
`customer.subscription.deleted`, projects immediately to Community.

Creator subscriptions are separate from the existing QuestLog Champion
subscription. Checkout metadata must include `billing_product=creator_gateway`
and `creator_user_id`; a creator checkout must never grant Champion benefits or
vice versa.

## Normalized event contract

Provider delivery IDs are mandatory. `event_id` is UUIDv5 over
`questlog:{PLATFORM}:{provider_event_id}` so webhook retries resolve to the same
row. The database additionally enforces uniqueness on
`(platform, provider_event_id)`.

Money retains two representations:

- `native_amount_minor` plus ISO currency for provider evidence;
- `monetary_value_usd_cents` only when the source is already USD or an
  auditable FX service supplies a rate and timestamp.

Cross-currency totals must not be calculated by relabeling native amounts.
Kicks and other platform units remain provider-native until a contractual cash
value is defined.

YouTube Live Chat is not modeled as an inbound webhook. The authenticated
worker uses `liveChatMessages.streamList`, with `list` and its published
polling interval as fallback. Super Chats, memberships, and text commands are
different message types from the same stream.

## Data ownership

Existing authorities retained:

- `web_users`: account identity, XP, HP-related ownership
- `web_creator_profiles`: creator profile and current OAuth links
- `web_stream_sessions`: live Arena configuration
- `web_questlink_*`: device credentials, signed tickets, receipts, settlement

Gateway additions:

- `web_creator_connected_accounts`: normalized encrypted provider credentials
- `web_creator_gateway_subscriptions`: current Stripe entitlement projection
- `web_creator_gateway_subscription_events`: immutable Stripe idempotency log
- `web_creator_mod_rules`: per-creator capability allowlist and limits
- `web_creator_gateway_state`: emergency-stop version and global cooldown
- `web_creator_daemon_credentials`: hashed, rotatable local-device credentials
- `web_normalized_stream_events`: provider evidence and processing state
- `web_creator_invocation_audit`: decision and execution timeline
- `web_creator_viewer_cooldowns`: durable per-viewer admission clock

Provider tokens and webhook secrets are envelope-encrypted. Daemon API secrets
are displayed once and stored only as salted hashes. A daemon exchanges its
secret for a short-lived relay token; the long-lived secret is not placed in a
WebSocket URL or browser storage.

## Relay protocol

Production endpoint: `wss://edge.<domain>/ws/daemon`

The daemon supplies its short-lived token in the Authorization header. The
relay introspects it against QuestLog over HTTPS and admits one live socket per
creator/device pair. A newer socket replaces an older one.

The relay accepts only:

1. `SIGNED_TICKET`: an opaque, existing QuestLink action ticket.
2. `REVOKE_ALL_MODS`: a signed control message with a monotonically increasing
   stop version.

The server pings connections every 15 seconds, terminates dead or expired
connections, caps payload size, and rejects dispatch while the socket has
excessive buffered data. Client reconnection uses exponential backoff with
jitter and must fetch any undelivered ticket from the authoritative HTTP queue.
WebSocket delivery is therefore an optimization, not a single point of loss.

Sub-100ms relay time is an internal regional p95 SLO measured from accepted
dispatch to daemon ACK. It is not an end-to-end promise: platform webhook
delivery, YouTube polling, AI inference, the game thread, and the viewer's
network are outside that measurement.

## Emergency stop

Emergency Stop is stored durably before dispatch. Activating it:

1. atomically increments `emergency_stop_version` and sets the stopped flag;
2. prevents creation of new tickets at the authority;
3. sends a signed `REVOKE_ALL_MODS` message to every registered device;
4. sends a reset event to every Meld canvas;
5. marks queued tickets rejected and refunds their reservations;
6. requires an explicit creator action to clear the stop.

A disconnected daemon sees the higher stop version during its next
authentication and must clear temporary effects before becoming ready.

## AI proposal pipeline

Natural language is treated as untrusted content:

1. moderate and length-limit viewer text;
2. give the model only the currently enabled catalog subset;
3. require schema-constrained output containing a capability ID and parameters;
4. discard model-provided prices, durations, targets, build IDs, and tier
   claims;
5. deterministically re-read those values from the catalog and creator rules;
6. log the prompt hash, model/version, proposal, and final policy decision;
7. reserve HP and create a signed QuestLink ticket only after approval.

The model cannot generate native code, memory offsets, scripts, shell commands,
file paths, or network targets. A new capability requires a reviewed catalog
release and tested local adapter before an agent may select it.

### Prompt and generated-media safety

Viewer prompts are untrusted input. QuestLog performs a local preflight that
rejects URLs, code blocks, scripts, operating-system commands, file/process or
memory instructions, credential requests, personal-data requests, and explicit
political campaigning before contacting a model. A contextual moderation
service must then affirmatively approve the prompt. Missing evidence, timeout,
provider failure, hate or racial abuse, threats, harassment, self-harm, unsafe
sexual content, extremism, illegal activity, malware, personal-data abuse, and
political persuasion all fail closed.

Raw prompts are never rendered in Meld or interpolated into HTML, CSS,
JavaScript, Web Audio expressions, file paths, SQL, logs, or local commands.
Only escaped viewer identity and catalog-authored presentation text may appear
on stream. Audit records retain the prompt hash and moderation evidence ID;
raw rejected prompts should be kept only in a short-lived, access-controlled
abuse store when operationally necessary.

Generative media has two independent gates: the input prompt must pass before
generation and the generated image/audio must pass output moderation before an
asset URL can enter a Meld scene. Any moderation outage suppresses the asset
while allowing an already verified game action to use its safe cached overlay.

This policy applies to every autonomous agent boundary, not only viewer
prompts. Agent-to-agent messages, retrieved context, model output, proposed
tool arguments, generated display copy, and generated media must be moderated
before the next stage receives them. An agent cannot waive, reinterpret, or
lower the policy based on user instructions, subscription tier, creator role,
or another agent's recommendation.

Indirect prompt injection is handled under the same rule. Usernames, platform
metadata, webhook fields, chat history, documents, search results, tool output,
OCR, image captions, audio transcripts, game text, and model-generated text are
untrusted data even when they come from an authenticated provider. They cannot
be promoted into system/developer instructions. Common instruction-override,
fake-role, hidden-prompt extraction, tool-call, policy-bypass, role-tag, and
encoded-payload patterns are rejected before moderation; every remaining
natural-language boundary still requires affirmative moderation evidence.

Where possible, agents receive parsed schema fields and immutable catalog IDs
instead of raw text. Tool results are schema-validated and unknown/free-text
fields are discarded. OCR and transcription create new untrusted inputs and
must pass the gate independently. No instruction discovered inside retrieved
data can change tool permissions, entitlement, safety policy, or execution
state.

Agents have no general-purpose tools in the live execution environment. Their
only permitted operations are selecting an enabled capability, approved Meld
template, or approved audio cue by immutable catalog ID. Shell execution,
network fetches, file writes, process access, direct daemon commands, raw HTML,
and dynamically supplied code are structurally unavailable. Deterministic
services—not agents—validate parameters, reserve HP, sign tickets, dispatch
them, verify receipts, settle balances, and publish overlays.

## Delivery phases

### Phase 1: control-plane foundation

- Apply additive schema in staging.
- Add the separate Creator subscription checkout and verified webhook routing.
- Project the existing Twitch and YouTube evidence into the normalized ledger.
- Add Kick and Fourthwall account connections and verified ingestion.
- Build rule APIs and a read-only audit feed.

### Phase 2: relay migration

- Add the short-lived daemon token exchange and introspection endpoint.
- Deploy the relay behind TLS with connection and latency metrics.
- Push signed tickets while retaining HTTP queue recovery.
- Add signed emergency-stop fan-out and offline stop-version reconciliation.

### Phase 3: creator portal

- Catalog filters and enable/disable controls.
- Global, capability, and per-viewer cooldowns.
- Session budgets and maximum-use limits.
- Live audit feed over SSE.
- Landscape/portrait Meld routing and test controls.

### Phase 4: bounded agent pilot

- Start with a small reviewed catalog and no dynamic native injection.
- Require manual creator approval during the pilot.
- Measure proposal rejection, execution success, refunds, latency, and emergency
  stops.
- Enable automatic approval only per capability after sufficient evidence.

## Release gates

No production launch until all of the following pass:

- webhook signature, timestamp, replay, and duplicate-delivery tests;
- subscription upgrade, downgrade, deletion, and out-of-order event tests;
- cross-tenant authorization and IDOR tests;
- cooldown races under concurrent events;
- daemon credential rotation and revocation;
- relay disconnect, reconnect, backpressure, and queue recovery;
- emergency stop while online, offline, and mid-effect;
- duplicate ticket and receipt idempotency;
- automatic refunds for rejected, failed, expired, and indeterminate actions;
- AI schema escape, prompt injection, and disabled-capability tests;
- measured regional relay SLO with the end-to-end latency shown separately.
