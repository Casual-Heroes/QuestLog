"""Fixed game/source ownership adapters; no caller-selected tables or actors."""
from dataclasses import dataclass
import json
import hashlib

from sqlalchemy import inspect, text

from .game_services import fail, integer
from .registry import ER_BUILD_COLUMNS, ERR_BUILD_COLUMNS


@dataclass(frozen=True)
class Source:
    table: str
    owner: str
    columns: tuple
    game_column: str = ''
    game_value: str = ''
    mode: str = ''
    exclude_deleted: bool = False


COMMON = ('id','name','description','created_at','updated_at','is_public','source_release_id')
BUILD_SOURCES = {
    'elden_ring': Source('sl_er_builds','user_id',ER_BUILD_COLUMNS),
    'err': Source('sl_err_builds','user_id',ERR_BUILD_COLUMNS),
    'nrftw': Source('sl_builds_v2','user_id',(*COMMON,'catalog_release_id','schema_version','payload_json'),
                    'game_key','no_rest_for_the_wicked'),
    'mortal_shell_2': Source('ms2_builds','user_id',(*COMMON,'snapshot_json')),
    'crimson_desert': Source('cd_builds','user_id',(*COMMON,'snapshot_json')),
    'remnant_2': Source('r2_builds','user_id',(*COMMON,'primary_archetype_id',
        'secondary_archetype_id','primary_skill_id','secondary_skill_id','amulet_id','trait_points_json','notes')),
    'dragons_dogma_2': Source('sl_wiki_builds','user_id',(*COMMON,'state_json'),'game_id','dragons_dogma_2'),
    'enshrouded': Source('sl_wiki_builds','user_id',(*COMMON,'state_json'),'game_id','enshrouded'),
    'helldivers_2': Source('web_hd2_loadout_templates','owner_id',(*COMMON,'armor','helmet','cape','primary','secondary','support','throwable')),
}
JOURNEY_COLUMNS = ('id','build_id','build_name','game_mode','death_count','session_death_count',
    'started_at','ended_at','is_public','is_paused','listener_session_sec','app_session_sec',
    'last_attempted_boss','last_attempted_boss_key','last_death_boss')
JOURNEY_SOURCES = {
    game: Source('sl_collection_sessions','user_id',JOURNEY_COLUMNS,'game',
        'elden_ring' if game == 'err' else game, 'err' if game == 'err' else 'vanilla' if game == 'elden_ring' else '',True)
    for game in ('elden_ring','err','nrftw','mortal_shell_2','crimson_desert','dragons_dogma_2','enshrouded','remnant_2')
}
LEGACY_R2 = Source('r2_runs','user_id',('id','build_id','name','run_type',
    'is_active','is_public','is_hardcore','death_count','session_death_count','bosses_killed',
    'items_found','created_at','completed_at'))
SOURCES = {'builds': BUILD_SOURCES, 'journeys': JOURNEY_SOURCES}
SOURCES['legacy_journeys']={'remnant_2':LEGACY_R2}
from .registry import OWNED_RESOURCES
for _entry in OWNED_RESOURCES['ffxiv']:
    _kind={'deep_dungeon_runs':'dd_runs','field_operations':'field_ops'}.get(_entry.key,_entry.key)
    SOURCES.setdefault(_kind,{})['ffxiv']=Source(_entry.table,_entry.owner_column,_entry.columns)
SOURCES['dd_bests']={'ffxiv':Source('web_ffxiv_dd_pb','user_id',('id','dungeon','floor_end','kos','job','party_size','is_clear','run_at'))}
for _game in ('dragons_dogma_2','enshrouded','crimson_desert'):
    SOURCES.setdefault('collections',{})[_game]=Source('sl_wiki_player_records','user_id',
        ('id','stable_id','record_state','purpose','personal_note','is_current_objective',
         'is_up_next','is_checklist','connected_build_id','created_at','updated_at'),'game_id',_game)
for _kind,_table,_fields in (
    ('characters','web_hd2_characters',('name','level','title','notes','armor','helmet','cape','primary','secondary','support','throwable')),
    ('destroyers','web_hd2_destroyers',('name','captain','unlocked_upgrades')),
    ('war_records','web_hd2_war_records',('callsign','character_id','character_name','level')),
):
    if _kind=='war_records':
        from app.helldivers_2.models import WAR_STAT_FIELDS
        _fields=(*_fields,*WAR_STAT_FIELDS)
    SOURCES.setdefault(_kind,{})['helldivers_2']=Source(_table,'owner_id',(*COMMON,*_fields))


def resource_kind(kind):
    return {'builds':'build','journeys':'journey'}.get(kind,kind)


PROGRESS={
    'bosses':('sl_session_bosses',('boss_key','boss_name','location','region','tier','is_defeated','defeated_at','display_order')),
    'items':('sl_collection_item_status',('id','item_id','item_name','item_type','location_hint','is_collected','collected_at','collection_method')),
    'deaths':('sl_death_events',('id','boss_key','boss_name','died_at','life_duration_sec')),
}


def progress(db,owner,game,identity,section,*,limit=25,offset=0,field=''):
    # Parent is owner/game authorized before child/table selection. Child rows
    # also join the owner; an opaque/numeric identity alone never grants access.
    page(db,owner,game,'journeys',identity=identity,limit=1)
    if section=='objectives':
        from app.journeys.state import load_journey_state,SOURCE_SOULSLIKE
        from .game_intelligence import _redact
        from .game_services import slice_data
        spec=source(game,'journeys')
        mode=" AND game_mode='err'" if spec.mode=='err' else " AND COALESCE(game_mode,'vanilla')='vanilla'" if spec.mode else ''
        token=db.execute(text('SELECT session_token FROM sl_collection_sessions WHERE id=:id AND user_id=:owner '
            'AND game=:game AND COALESCE(is_archived,0)!=2'+mode),
            {'id':identity,'owner':owner,'game':spec.game_value}).scalar_one_or_none()
        if not token:fail('not_found',404)
        state=load_journey_state(db,source_type=SOURCE_SOULSLIKE,source_id=token,owner_user_id=owner,is_owner=True)
        return {'schema':'questlog.journey-objectives.v1','game':game,'read_only':True,
            **slice_data(_redact(state,[token]),field=field,limit=limit,offset=offset)}
    if field:fail('unsupported_input_fields')
    if section not in PROGRESS:fail('unsupported_progress_section',422)
    table,fields=PROGRESS[section]
    existing={c['name'] for c in inspect(db.get_bind()).get_columns(table)}
    fields=[key for key in fields if key in existing]
    if not fields or 'session_id' not in existing:fail('progress_unavailable',503)
    columns=','.join('c.`'+key+'`' for key in fields)
    order='c.id' if 'id' in existing else 'c.boss_key'
    spec=source(game,'journeys')
    mode=" AND j.game_mode='err'" if spec.mode=='err' else " AND COALESCE(j.game_mode,'vanilla')='vanilla'" if spec.mode else ''
    rows=db.execute(text(f'SELECT {columns} FROM `{table}` c JOIN sl_collection_sessions j ON j.id=c.session_id '
        f'WHERE j.id=:id AND j.user_id=:owner AND j.game=:game AND COALESCE(j.is_archived,0)!=2{mode} '
        f'ORDER BY {order} LIMIT :limit OFFSET :offset'),
        {'id':identity,'owner':owner,'game':spec.game_value,'limit':limit+1,'offset':offset}).mappings().all()
    return {'schema':'questlog.journey-progress.v1','game':game,'section':section,
        'results':[_clean(dict(row)) for row in rows[:limit]],
        'next_offset':offset+limit if len(rows)>limit else None,'read_only':True}


def source(game, kind):
    value = SOURCES.get(kind, {}).get(game)
    if value is None:fail('unsupported_owned_resource',422)
    return value


def calculation_snapshot(db,owner,game,identity):
    record=page(db,owner,game,'builds',identity=identity,limit=1)['results'][0]
    data=record['data']
    if game in {'err','elden_ring'}:
        from app.questlog_web.soulslike_build_history import snapshot_from_row
        if any(data.get(key) is None for key in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')):
            fail('saved_snapshot_requires_explicit_legacy_review',409)
        for field,expected in [('spells',list),('weapon_upgrade_levels',dict),('curio_selections',dict),('rune_inventory',list)]:
            value=data.get(field)
            if value in (None,''):continue
            try:value=json.loads(value) if isinstance(value,str) else value
            except (ValueError,TypeError):fail('saved_snapshot_requires_explicit_legacy_review',409)
            if not isinstance(value,expected):fail('saved_snapshot_requires_explicit_legacy_review',409)
        snapshot=snapshot_from_row(data,game)
    else:
        field={'mortal_shell_2':'snapshot','crimson_desert':'snapshot','nrftw':'payload',
            'remnant_2':'state','dragons_dogma_2':'state','enshrouded':'state'}.get(game)
        snapshot=data.get(field) if field else None
    if not isinstance(snapshot,dict):fail('saved_snapshot_requires_explicit_legacy_review',409)
    return snapshot,{'id':identity,'read_revision':record['read_revision']}


def _columns(db, spec):
    names = {row['name'] for row in inspect(db.get_bind()).get_columns(spec.table)}
    if not {'id',spec.owner}.issubset(names):fail('owned_source_unavailable',503)
    required = {spec.game_column} if spec.game_column else set()
    if spec.mode:required.add('game_mode')
    if spec.exclude_deleted:required.add('is_archived')
    if not required <= names:fail('owned_source_unavailable',503)
    # Capability/share/session values are never selected, even if a source
    # registry includes them for the legacy gateway's separate purpose.
    return list(dict.fromkeys(key for key in spec.columns if key in names and 'token' not in key.lower()))


def _where(spec):
    value = f'`{spec.owner}`=:owner'
    if spec.game_column:value += f' AND `{spec.game_column}`=:game'
    if spec.mode == 'err':value += " AND game_mode='err'"
    elif spec.mode:value += " AND COALESCE(game_mode,'vanilla')='vanilla'"
    if spec.exclude_deleted:value += ' AND COALESCE(is_archived,0)!=2'
    return value


def _clean(value):
    if isinstance(value,dict):
        return {str(key):_clean(child) for key,child in value.items()
                if not any(word in str(key).lower() for word in ('token','password','secret','api_key','save_path','filesystem'))
                and key not in {'user_id','owner_id','owner_user_id'}}
    if isinstance(value,list):return [_clean(child) for child in value]
    return value


def _project(row, game, kind):
    row = dict(row)
    for key in tuple(row):
        if key.endswith('_json'):
            raw = row.pop(key)
            if raw:
                if isinstance(raw,str) and len(raw.encode()) > 2*1024*1024:
                    fail('saved_snapshot_too_large',413)
                try:
                    value = json.loads(raw) if isinstance(raw,str) else raw
                    row[key[:-5]] = value
                except (ValueError,UnicodeError):
                    row[key[:-5]] = None
                    row.setdefault('warnings',[]).append('invalid_legacy_'+key)
    # Keep exact native saved state. Repairs, normalization, migration and any
    # fallback to a different build are prohibited on this read path.
    if game == 'remnant_2' and kind == 'builds':
        from app.remnant_2.views import _decode_release_build
        # The site's v2 state is stored in trait_points_json, not notes.
        row['state'] = _decode_release_build(json.dumps(row.get('trait_points')))
    identity=row.pop('id')
    data=_clean(row)
    return {'schema':'questlog.owned-game-record.v1','game':game,'kind':kind,
            'id':identity,'data':data,'read_only':True,
            'read_revision':hashlib.sha256(json.dumps(data,sort_keys=True,default=str).encode()).hexdigest()}


def page(db, owner, game, kind, *, limit=25, offset=0, identity=None):
    spec = source(game,kind)
    columns = _columns(db,spec)
    if identity is None:
        # Discovery is lightweight; full native state lives on the exact
        # owner-bound detail/data routes, not in every list item.
        summary={'id','name','description','created_at','updated_at','is_public','source_release_id',
            'build_name','game_mode','death_count','ended_at','started_at','is_active','is_hardcore',
            'character_name','world','active_job','content_key','dungeon','zone','card_id','callsign','level','title',
            'stable_id','record_state','purpose','is_current_objective','is_up_next','is_checklist',
            'floor_end','kos','job','party_size','is_clear','run_at'}
        columns=[key for key in columns if key in summary]
    params = {'owner':owner,'game':spec.game_value,'limit':limit+1,'offset':offset}
    where = _where(spec)
    if identity is not None:
        params['identity'] = integer(identity,1,2**63-1)
        where += ' AND id=:identity'
    rows = db.execute(text('SELECT '+','.join('`'+key+'`' for key in columns)+
        f' FROM `{spec.table}` WHERE {where} ORDER BY id DESC LIMIT :limit OFFSET :offset'),params).mappings().all()
    if identity is not None and not rows:fail('not_found',404)
    results = [_project(row,game,kind) for row in rows[:limit]]
    if game == 'remnant_2' and kind == 'builds':
        from sqlalchemy import bindparam
        attachments = {'weapons':('r2_build_weapons',('slot','weapon_id','mod_id','mutator_id')),
                       'armor':('r2_build_armor',('slot','armor_id')),
                       'rings':('r2_build_rings',('slot','ring_id'))}
        for name,(table,fields) in attachments.items():
            if not results:continue
            statement=text('SELECT c.build_id,'+','.join('c.'+key for key in fields)+
                f' FROM {table} c JOIN r2_builds b ON b.id=c.build_id WHERE b.user_id=:owner AND c.build_id IN :ids').bindparams(bindparam('ids',expanding=True))
            children=db.execute(statement,{'owner':owner,'ids':[row['id'] for row in results]}).mappings().all()
            for row in results:
                row['data'][name]=[{k:v for k,v in child.items() if k!='build_id'} for child in children if child['build_id']==row['id']]
    return {'schema':'questlog.owned-game-records.v1','game':game,'kind':kind,'results':results,
            'projection':'detail' if identity is not None else 'summary_use_detail_for_full_state',
            'next_offset':offset+limit if len(rows)>limit else None}


def native_page(db, owner, game, kind, *, limit=25, offset=0, public_id=None):
    from app.alfador_tracker import reads
    identity = None
    native_kind = resource_kind(kind)
    if public_id is not None:
        identity = resolve_native(db,owner,game,native_kind,public_id)
    result=page(db,owner,game,kind,limit=limit,offset=offset,identity=identity)
    for row in result['results']:
        row['id']=reads.resource_id(db,owner,native_kind,game,row['id'])
        # Source-linked IDs are not independently authorized native references.
        row['data'].pop('build_id',None)
    return result


def resolve_native(db, owner, game, kind, public_id):
    from app.alfador_tracker import schema as s
    from app.alfador_tracker.protocol import identifier
    from sqlalchemy import select
    source(game,{'build':'builds','journey':'journeys'}.get(kind,kind))
    identifier(public_id)
    row=db.execute(select(s.resources).where(s.resources.c.id==public_id,
        s.resources.c.owner_id==owner,s.resources.c.kind==kind,s.resources.c.game==game)).mappings().first()
    if not row:fail('not_found',404)
    # Resolve metadata only; callers still reauthorize the backing owner/game row.
    return int(row['source_id'])
