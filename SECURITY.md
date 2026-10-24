# Security Policy

## Supported Versions

QuestLog does not currently publish semantic-versioned releases. Security
updates are applied to the current production service and the current default
branch.

| Version or surface | Supported |
| --- | --- |
| Current QuestLog production deployment | Yes |
| Current `main` branch | Yes |
| Older commits, retired branches, and unsupported forks | No |

If a vulnerability in an older revision also affects production or `main`,
please report it.

## Reporting a Vulnerability

Report vulnerabilities privately to
[security@casual-heroes.com](mailto:security@casual-heroes.com).

Do not open a public GitHub issue or publicly disclose the vulnerability before
we have investigated it. Include:

- the affected page, route, component, or commit;
- the security impact and required preconditions;
- concise reproduction instructions;
- the account type used during testing; and
- screenshots or redacted request and response examples when useful.

Do not include live passwords, tokens, session cookies, private keys, or other
credentials in an issue or proof of concept. If you discover an exposed
credential, identify its type and location and stop using it.

We aim to:

- acknowledge reports within 3 business days;
- provide an initial assessment within 5 business days;
- provide progress updates during remediation; and
- remediate accepted findings within 90 days or explain why additional time is
  required.

Accepted reports will be assigned a severity and remediation plan. If a report
is declined, we will explain whether it could not be reproduced, does not cross
a supported security boundary, or is outside the policy.

## Scope

This policy covers:

- the QuestLog code and deployment configuration in this repository;
- `https://questlog.casual-heroes.com`;
- QuestLog accounts, profiles, communities, posts, LFGs, and game tools;
- authentication, sessions, identity linking, authorization, and moderation;
- QuestLog-managed Discord, Fluxer, webhook, and game-server integration
  boundaries; and
- administrative, monitoring, staging, and agent-control surfaces included in
  this repository.

Third-party platforms are covered only where QuestLog's handling of their data,
credentials, callbacks, or permissions creates the vulnerability.

## Security Invariants

The following properties must hold:

- Authentication and authorization are enforced server-side before protected
  data is returned or state is changed.
- Account bans and suspensions cannot be bypassed through linked identities,
  Discord, Fluxer, email changes, two-factor authentication, or recovery flows.
- User-controlled content is treated as untrusted and cannot execute as HTML,
  JavaScript, templates, SQL, shell commands, or model/tool instructions.
- CSRF, SSRF, SQL injection, XSS, unsafe redirects, and object-level
  authorization bypasses are blocked at the appropriate trust boundary.
- Secrets remain server-side and are loaded from protected configuration rather
  than source code, templates, browser responses, logs, or repository history.
- Webhooks and service-to-service requests are authenticated, validated,
  replay-resistant where appropriate, and limited to the required authority.
- Tenant, account, community, and private administrative data remain isolated.
- AI or agent output is untrusted. Authorization and tool permissions are
  enforced outside the model, and prompt content cannot expand authority.
- Production and staging credentials, data, cookies, hosts, and service
  identities remain isolated.

## Safe Testing and Exclusions

Only test accounts and data you own or have explicit permission to use. Stop
testing and report immediately if you access another person's data.

Do not perform denial-of-service testing, destructive actions, social
engineering, credential stuffing, automated high-volume scanning, or testing
that sends messages or notifications to uninvolved users.

Third-party services, physical infrastructure, theoretical weaknesses without
a realistic security impact, and ordinary bugs without a security boundary are
outside scope.

Additional safe-harbour, disclosure, and recognition details are maintained in
`app/docs/security.md`.
