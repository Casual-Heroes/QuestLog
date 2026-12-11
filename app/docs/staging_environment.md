# QuestLog development and staging environment

QuestLog development must never run with the production environment file.
Both Django's ORM database and the SQLAlchemy QuestLog database must be
isolated.

## Required environment

The private development environment file must contain at least:

```dotenv
QUESTLOG_ENVIRONMENT=development
DJANGO_SECRET_KEY=<development-only value>
ENCRYPTION_KEY=<development-only Fernet key>
BOT_INTERNAL_SECRET=<development-only value>
QUEST_CONTROL_DISCORD_SECRET=<distinct development-only Discord value>
QUEST_CONTROL_FLUXER_SECRET=<distinct development-only Fluxer value>

DJANGO_DB_NAME=django_webapp_test
DJANGO_DB_USER=<test-only user>
DJANGO_DB_PASSWORD=<test-only password>
DJANGO_DB_HOST=localhost
DJANGO_DB_PORT=3306

WARDEN_DB_NAME=questlog_test
WARDEN_DB_USER=<test-only user>
WARDEN_DB_PASSWORD=<test-only password>
WARDEN_DB_HOST=localhost
WARDEN_DB_PORT=3306
```

Database names are required to include `dev`, `test`, or `staging`. Django
refuses to start otherwise.

Do not add AMP, bot, production OAuth, SMTP, webhook, or Stripe credentials.
Non-production settings blank those credentials as defense in depth.

## Retired staging credential quarantine

The legacy `/srv/ch-webserver-test` checkout must remain offline. Its copied
production credentials have been removed and must not be restored. Production
credentials are not rotated, copied, or used by navigation-focused staging.

Before restoring a persistent staging service:

1. Keep `questlog-test.service` stopped and disabled. Keep the legacy Gunicorn
   entrypoint non-executable as a second launch guard.
2. Leave AMP, Discord OAuth, Discord bot, internal bot API, IGDB, Steam, Stripe,
   YouTube, Twitch, SMTP, and webhook credentials blank. The non-production
   settings enforce this as defense in depth.
3. Generate staging-only Django, encryption, audit-salt, internal-service, and
   database credentials. Rotate the `questlog_test` database user's password to
   match the new private staging environment.
4. Use separate OAuth applications and staging callback URLs, or leave OAuth
   integrations disabled in staging.
5. Store the new staging environment outside the checkout with mode `0600`.
   Point `QUESTLOG_ENV_FILE` at that file; do not generate it from a script
   containing literal values.
6. Run a credential-name and secret-fingerprint scan across the checkout and
   confirm no production credential is present.
7. Run Django checks, migration planning, automated tests, and a local health
   check before making Gunicorn executable and enabling the service.

Do not restore that legacy directory. The supported persistent environment is
the new `/srv/ch-webserver-staging` deployment described in
`app/docs/questlog_staging_warden_operations.md`.

## Local development server

```bash
QUESTLOG_ENV_FILE=/absolute/path/to/.env.dev \
DJANGO_SETTINGS_MODULE=casualsite.settings_dev \
python manage.py runserver 127.0.0.1:8001
```

Use an SSH tunnel from the development workstation:

```bash
ssh -L 8001:127.0.0.1:8001 <user>@<server>
```

Then visit `http://127.0.0.1:8001/`.

## Palworld snapshot parser on Server A

The snapshot command uses PalSav-Flex for Oodle and zlib saves. Server A
supplies the native `palooz` wheel and a QuestLog build of PalSav-Flex
`0.2.0+questlog.1`. The build preserves the parser source and enables its
existing standard-library JSON fallback by removing the mandatory `orjson`
dependency. The repository's web requirements can be installed independently.

Build the PalSav wheel with the upstream archive pinned in
`deploy/bin/build-palsav-without-orjson` and a durable output directory.

```bash
bash deploy/bin/questlog-stage -- bash deploy/bin/build-palsav-without-orjson \
    /path/to/reviewed-upstream.tar.gz /path/to/reviewed-wheelhouse
```

Validate a separate replacement environment with the web requirements, the
reviewed PalSav wheel and the existing `palooz` wheel. Before activating it,
run `python -m pip check`, confirm neither `pip show orjson` nor
`importlib.util.find_spec("orjson")` finds a copy, and verify synthetic Oodle
and zlib saves through the snapshot parser. Installing a new requirements
file over the old environment alone leaves removed packages installed.

## Raw SQL table parity

Most QuestLog tables are created from the SQLAlchemy models. A small set is
owned by bot or feature-specific SQL and is not currently represented by a
checked-in model or complete migration:

- `fluxer_member_xp`
- `fluxer_lfg_posts`
- `palworld_snapshots` and its player and Pal snapshot tables
- `sl_collection_sessions` and its related run tracking tables

Do not create partial versions of these tables from page errors or copy
production data into staging. Before full integration testing, add or obtain a
reviewed, schema-only migration from the component that owns each table and run
it only against `questlog_test`.

The network leaderboard and the Survival and SoulsLike landing pages detect
missing optional tables and continue with the data available in staging.
Individual tools that depend on those raw tables still require the reviewed
schema-only migrations before their full data flows can be tested.

## Promotion

1. Develop on a feature branch.
2. Merge the feature into `dev`.
3. Deploy `dev` to the isolated staging worktree.
4. Run tests and browser acceptance checks.
5. Merge the tested commit into `main`.
6. Deploy `main` to production.
