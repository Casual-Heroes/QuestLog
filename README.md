# QuestLog

QuestLog is a gaming companion and community home from Casual Heroes. Plan a build, pick up where you left off, or find a group for your next run.

[Open QuestLog](https://questlog.casual-heroes.com/) · [Browse Game Hubs](https://questlog.casual-heroes.com/game-hubs/) · [Find a group](https://questlog.casual-heroes.com/lfg/)

## What you can do

- **Look up a game.** Game Hubs bring together builds, maps, equipment, quests, and boss data. Tools and data coverage vary by game.
- **Keep a Journey.** Track objectives, milestones, and progress over multiple play sessions. Supported games can also capture events through Alfador Desktop. Share a view-only Journey when the game’s Journey tools support it.
- **Play with others.** Find or post a group, join events, and see what your Community is doing. A Community can cover many games. A Player Hub gives a guild, clan, or game-specific hangout its own space. Communities can live on QuestLog and optionally connect to Discord or Fluxer.
- **Use game-specific tools.** The [FFXIV hub](https://questlog.casual-heroes.com/ffxiv/) includes character profiles, collections, relics, Duty Clears, housing, and the market board. [WoW Forever](https://questlog.casual-heroes.com/mmo/wow-forever/) has its own hub with quest resources and an optional Battle.net character connection.
- COMING SOON FOR PUBLIC - Private Testing - **Ask Alfador.** [Alfador Web](https://questlog.casual-heroes.com/alfador/) and Alfador Desktop provide chat and voice. Game research and personal context depend on game support and the access the player allows.

## Run the website locally

Use Python 3.12 to match the website runtime and a local MySQL or MariaDB instance. Depending on your system, installing `mysqlclient` may require a C compiler, `pkg-config`, and the MySQL or MariaDB client development headers.

From the repository root in a Bash shell:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env.dev
export QUESTLOG_ENV_FILE="$PWD/.env.dev"
export DJANGO_SETTINGS_MODULE=casualsite.settings_dev
```

Set `QUESTLOG_ENVIRONMENT=development` in `.env.dev`. Provision two empty local databases and configure both the `DJANGO_DB_*` and `WARDEN_DB_*` settings. The first database holds Django data. The second holds QuestLog’s SQLAlchemy data. Use development-only keys and credentials and names such as `django_webapp_dev` and `questlog_dev`. See the [development and staging guide](app/docs/staging_environment.md) for the required settings and isolation rules.

With the development environment configured:

```bash
python manage.py check
python manage.py migrate --database=default
python manage.py runserver 127.0.0.1:8001
```

Open [the local site](http://127.0.0.1:8001/). Django migrations initialize the default database. Features that use SQLAlchemy tables, bot-owned tables, or versioned game catalogs also need their component’s schema or data setup. Follow the component instructions for the feature you’re working on. A fresh checkout can lack production catalog snapshots and integration data.

## Find the code

Start with the URL you want to change. Find it in the [root URL configuration](casualsite/urls.py), the [application routes](app/urls.py), or the [QuestLog routes](app/questlog_web/urls.py). Follow the route to its view, then look for the template passed to `render()`. Many public pages use the [shared QuestLog layout](app/questlog_web/templates/questlog_web/base_web.html).

| Area | Start here |
| --- | --- |
| Website shell, accounts, shared templates | [`app/questlog_web/`](app/questlog_web/) |
| Communities, Player Hubs, posts, and group access | [`app/communities_social/`](app/communities_social/) |
| Play Together and group delivery | [`app/lfg/`](app/lfg/) |
| Shared Journey state and game tools | [`app/journeys/`](app/journeys/), [`app/ffxiv/`](app/ffxiv/), [`app/elden_ring_reforged/`](app/elden_ring_reforged/) |
| Alfador Web, Desktop Tracker APIs, and research | [`app/alfador_ai/`](app/alfador_ai/), [`app/alfador_tracker/`](app/alfador_tracker/), [`app/corvus_gateway/`](app/corvus_gateway/) |
| Admin, Work Approvals, and handoffs | [`app/admin_operations/`](app/admin_operations/), [`questlog_dispatcher/`](questlog_dispatcher/), [`questlog_handoff_reviews/`](questlog_handoff_reviews/) |
| Django settings and SQLAlchemy database sessions | [`casualsite/settings.py`](casualsite/settings.py), [`app/db.py`](app/db.py) |

The web application uses Django templates and JavaScript, with Django’s ORM and SQLAlchemy handling different parts of storage. Production serves the website through Gunicorn and nginx. Alfador Core, Desktop, and the community bots connect as separate components.

## Contribute and operate

- Read the [repository instructions](AGENTS.md) before editing. Run checks for the affected feature and exercise the normal user flow in development or staging.
- On Server A, use [`questlog-stage`](deploy/bin/questlog-stage) for temporary builds, test runs, and extraction. See the [deployment files](deploy/) and [decision records](DECISION-DOCUMENTS.md) for release-specific checks and activation procedures.
- Keep credentials in local or managed environment files. Use the [security policy](SECURITY.md) to report vulnerabilities privately.
- Find feature and integration notes in [`app/docs/`](app/docs/), source details in [Asset Provenance](ASSET_PROVENANCE.md), and credits in [Third-Party Notices](THIRD_PARTY_NOTICES.md).

## License

QuestLog is licensed under the [GNU Affero General Public License v3.0](LICENSE). See [Third-Party Notices](THIRD_PARTY_NOTICES.md) for separately licensed material.
