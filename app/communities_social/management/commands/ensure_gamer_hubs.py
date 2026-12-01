from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect

from app.communities_social.gamer_hubs import GamerHub, GamerHubSlug, assign_hub_slug, hub_table_available
from app.db import get_db_session
from app.questlog_web.models import WebCommunity


class Command(BaseCommand):
    help = 'Create or check Gamer Hubs metadata and stable public slugs.'

    def add_arguments(self, parser):
        modes = parser.add_mutually_exclusive_group()
        modes.add_argument('--check', action='store_true')
        modes.add_argument('--preflight', action='store_true')

    def handle(self, *args, **options):
        with get_db_session() as db:
            catalog = inspect(db.connection())
            source_key = next((column for column in catalog.get_columns(WebCommunity.__tablename__)
                               if column['name'] == 'id'), None)
            fk_type = GamerHub.__table__.c.community_id.type
            if (not source_key or type(source_key['type'].as_generic()) is not type(fk_type)
                    or getattr(source_key['type'], 'unsigned', False)):
                raise CommandError('Community primary key is incompatible with the Gamer Hubs foreign keys.')
            exists = hub_table_available(db)
            if options['preflight'] and not exists:
                self.stdout.write('Additive Gamer Hubs table creation is pending.')
                return
            if not options['check'] and not options['preflight'] and not exists:
                GamerHub.__table__.create(db.connection(), checkfirst=True)
            if not hub_table_available(db):
                raise CommandError('Gamer Hubs metadata table is unavailable.')
            catalog = inspect(db.connection())
            table = GamerHub.__tablename__
            columns = catalog.get_columns(table)
            primary = catalog.get_pk_constraint(table)['constrained_columns']
            foreign = {
                (tuple(key['constrained_columns']), key['referred_table'], tuple(key['referred_columns']))
                for key in catalog.get_foreign_keys(table)
            }
            required = {((column,), WebCommunity.__tablename__, ('id',))
                        for column in ('community_id', 'parent_id')}
            if ({column['name'] for column in columns} != set(GamerHub.__table__.columns.keys())
                    or primary != ['community_id'] or foreign != required):
                raise CommandError('Gamer Hubs metadata does not match the reviewed schema.')
            slug_table = GamerHubSlug.__tablename__
            if not catalog.has_table(slug_table):
                if options['preflight']:
                    self.stdout.write('Gamer Hub slug table creation and backfill are pending.')
                    return
                if options['check']:
                    raise CommandError('Gamer Hub slug table is unavailable.')
                GamerHubSlug.__table__.create(db.connection(), checkfirst=True)
                catalog = inspect(db.connection())
            slug_foreign_keys = catalog.get_foreign_keys(slug_table)
            if (catalog.get_pk_constraint(slug_table)['constrained_columns'] != ['community_id']
                    or not any(key['column_names'] == ['slug']
                               for key in catalog.get_unique_constraints(slug_table))
                    or not any(key['constrained_columns'] == ['community_id']
                               and key['referred_table'] == table
                               and key['referred_columns'] == ['community_id']
                               for key in slug_foreign_keys)):
                raise CommandError('Gamer Hub slug constraints do not match the reviewed schema.')
            missing = db.query(WebCommunity.id, WebCommunity.name).join(
                GamerHub, GamerHub.community_id == WebCommunity.id,
            ).outerjoin(GamerHubSlug, GamerHubSlug.community_id == GamerHub.community_id).filter(
                GamerHubSlug.community_id.is_(None),
            ).order_by(WebCommunity.id).all()
            if options['preflight'] or options['check']:
                if missing and options['check']:
                    raise CommandError(f'{len(missing)} Gamer Hubs still need public slugs.')
                self.stdout.write(f'{len(missing)} Gamer Hub slugs pending.')
            else:
                for hub_id, name in missing:
                    assign_hub_slug(db, hub_id, name)
                self.stdout.write(f'{len(missing)} Gamer Hub slugs assigned.')
        self.stdout.write(self.style.SUCCESS('Gamer Hubs metadata and public slugs verified.'))
