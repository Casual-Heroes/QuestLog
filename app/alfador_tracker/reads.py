"""Whitelisted owner-bound projections, never the legacy bootstrap response."""
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json

from django.core import signing
from sqlalchemy import select, insert, text, bindparam
from sqlalchemy.exc import IntegrityError
from . import schema as s
from .protocol import TrackerError, identifier, opaque, purpose_hash

STATS = ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')
SLOTS = ('rh1','rh2','rh3','lh1','lh2','lh3')
BASE = ('id','name','total_level','class_id','updated_at',*STATS,
    *(f'{slot}_{field}' for slot in SLOTS for field in ('weapon_id','aow_name','affinity')),
    'helm_id','chest_id','gauntlet_id','leg_id',
    *(f'talisman_{i}_id' for i in range(1,5)), 'spells','spirit_ash_name','spirit_ash_upgrade',
    'tear_1_name','tear_2_name','weapon_upgrade_levels')
EXTRA = ('fortune_name','minor_fortune_name','curio_selections','rune_inventory',
    *(f'{slot}_{field}' for slot in SLOTS for field in ('enkindle_affix','enkindle_rarity')))
TABLES = {'elden_ring':'sl_er_builds','err':'sl_err_builds'}
JOURNEY_COLUMNS = ('id','build_id','build_name','game','game_mode','started_at','ended_at',
    'death_count','listener_session_sec','app_session_sec','timing_mode','is_paused')


def timestamp(value):
    if value is None:
        return None
    try:
        if isinstance(value, datetime):
            return value.replace(tzinfo=value.tzinfo or timezone.utc).isoformat().replace('+00:00','Z')
        return datetime.fromtimestamp(float(value),timezone.utc).isoformat().replace('+00:00','Z')
    except (TypeError,ValueError,OverflowError,OSError):
        return None


def now_text():
    return datetime.now(timezone.utc).isoformat().replace('+00:00','Z')


def revision(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()


def _count(value, maximum=2147483647):
    if isinstance(value,bool):
        return None
    try:
        n=int(value)
        return n if 0 <= n <= maximum and float(value)==n else None
    except (TypeError,ValueError,OverflowError):
        return None


def _json(value, expected, warnings):
    if value in (None,''):
        return expected()
    try:
        if isinstance(value,str):
            if len(value.encode()) > 131072:
                raise ValueError()
            value=json.loads(value,parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        if not isinstance(value,expected):
            raise ValueError()
        return value
    except (ValueError,TypeError):
        warnings.append('invalid_legacy_value')
        return expected()


def resource_id(db, owner, kind, game, source):
    predicate=(s.resources.c.owner_id==owner,s.resources.c.kind==kind,
               s.resources.c.game==game,s.resources.c.source_id==source)
    existing=db.execute(select(s.resources.c.id).where(*predicate)).scalar_one_or_none()
    if existing:
        return existing
    public=opaque()
    try:
        with db.begin_nested():
            db.execute(insert(s.resources).values(id=public,owner_id=owner,kind=kind,game=game,source_id=source))
    except IntegrityError:
        public=db.execute(select(s.resources.c.id).where(*predicate)).scalar_one()
    return public


def _resource(db,owner,kind,public):
    identifier(public)
    row=db.execute(select(s.resources).where(s.resources.c.id==public,
        s.resources.c.owner_id==owner,s.resources.c.kind==kind)).mappings().first()
    if not row or row['game'] not in TABLES:
        raise TrackerError('not_found',status=404)
    return row


def _cursor(owner,kind,game,offset):
    return signing.dumps({'owner':purpose_hash('cursor-owner',owner), 'kind':kind,
        'game':game,'offset':offset},salt='alfador-tracker-cursor-v1',compress=True)


def page_input(owner,kind,query):
    game=query.get('game','')
    if game and game not in TABLES:
        raise TrackerError('invalid_request')
    raw=query.get('limit','25')
    if not raw.isdigit() or not 1 <= int(raw) <= 50:
        raise TrackerError('invalid_request')
    offset=0
    if query.get('cursor'):
        try:
            if len(query['cursor'])>256:
                raise ValueError()
            cursor=signing.loads(query['cursor'],salt='alfador-tracker-cursor-v1',max_age=3600)
            if (cursor['owner']!=purpose_hash('cursor-owner',owner) or cursor['kind']!=kind
                    or cursor['game']!=game or type(cursor['offset']) is not int or not 0<=cursor['offset']<=10000):
                raise ValueError()
            offset=cursor['offset']
        except (signing.BadSignature,KeyError,ValueError,TypeError):
            raise TrackerError('invalid_cursor') from None
    return game,int(raw),offset


def _columns(game):
    return ','.join('`'+c+'`' for c in BASE)+','+','.join(
        '`'+c+'`' if game=='err' else 'NULL AS `'+c+'`' for c in EXTRA)


def _build(db,owner,game,source):
    row=db.execute(text(f'SELECT {_columns(game)} FROM `{TABLES[game]}` WHERE user_id=:owner AND id=:id'),
                   {'owner':owner,'id':source}).mappings().first()
    if not row:
        raise TrackerError('not_found',status=404)
    return dict(row)


def data_version(game):
    from app.questlog_web.er_err_regulation_release import VERSIONS
    return VERSIONS['err' if game=='err' else 'er']


def _build_summary(db,owner,game,row):
    return {'id':resource_id(db,owner,'build',game,row['id']), 'game':game,
        'name':str(row['name'] or '')[:120], 'revision':revision({'game':game,'version':data_version(game),'saved':dict(row)}),
        'updated_at':timestamp(row['updated_at']), 'rune_level':_count(row['total_level'],10000)}


def builds(db,owner,query):
    game,limit,offset=page_input(owner,'builds',query)
    selections=[]
    for key,table in TABLES.items():
        if not game or game==key:
            selections.append(f"SELECT {_columns(key)},'{key}' AS tracker_game FROM `{table}` WHERE user_id=:owner")
    rows=list(db.execute(text(' UNION ALL '.join(selections)+' ORDER BY updated_at DESC,id DESC,tracker_game ASC LIMIT :limit OFFSET :offset'),
        {'owner':owner,'limit':limit+1,'offset':offset}).mappings())
    items=[]
    for row in rows[:limit]:
        value=dict(row);key=value.pop('tracker_game')
        items.append(_build_summary(db,owner,key,value))
    return {'schema':'questlog.alfador-tracker.builds.v1','items':items,
        'next_cursor':_cursor(owner,'builds',game,offset+limit) if len(rows)>limit and offset+limit<=10000 else None,
        'observed_at':now_text()}


@lru_cache(maxsize=24)
def _catalog(game,category):
    from app.questlog_web.views_er_err_catalog import catalog_rows
    return {str(row.get('name') or '').casefold():row for row in catalog_rows(game,category)}


def _item(game,category,source=None,name=None):
    row=_catalog(game,category).get(str(name or '').casefold()) if name else None
    if row is None and type(source) is int:
        # Saves may hold exact regulation IDs rather than the older SQL catalog
        # IDs. Prefer the game-owned public record after a DB-name lookup misses.
        candidates=[r for r in _catalog(game,category).values()
                    if source==r.get('regulation_id',r.get('id'))]
        if len(candidates)==1:row=candidates[0]
    prefix='err' if game=='err' else 'er'
    singular={'weapons':'weapon','talismans':'talisman','classes':'class','spirits':'spirit','tears':'tear',
              'goods':'goods','ashes':'ash','fortunes':'fortune','curios':'curio','runeforging':'rune'}.get(category,category)
    if row:
        stable=row.get('stable_id') or f'{prefix}:{singular}:name-{revision(row["name"])[:24]}'
        return {'id':str(stable)[:96],'name':str(row['name'])[:160],'resolution':'resolved'}
    if source is None and not name:
        return None
    reference=str(source) if source is not None else revision(str(name))[:24]
    return {'id':f'{prefix}:{singular}:legacy-{reference}'[:96], 'name':str(name)[:160] if name else None,'resolution':'unresolved'}


def _names(db,table,ids,game):
    # Callers choose only these constant catalog tables, never request table names.
    if table not in ('sl_weapons','sl_armor','sl_talismans','sl_classes','sl_spells'):
        raise ValueError('Unsupported catalog')
    ids=sorted({int(i) for i in ids if isinstance(i,int) and not isinstance(i,bool) and i>=0})
    if not ids:
        return {}
    statement=text(f'SELECT id,name FROM `{table}` WHERE game=:game AND id IN :ids').bindparams(bindparam('ids',expanding=True))
    return {r[0]:r[1] for r in db.execute(statement,{'game':game,'ids':ids})}


def build_detail(db,owner,public):
    mapping=_resource(db,owner,'build',public);game=mapping['game']
    raw=_build(db,owner,game,mapping['source_id']);warnings=[]
    names={kind:_names(db,table,[raw.get(c) for c in columns],game) for kind,table,columns in (
        ('weapons','sl_weapons',[f'{slot}_weapon_id' for slot in SLOTS]),
        ('armor','sl_armor',['helm_id','chest_id','gauntlet_id','leg_id']),
        ('talismans','sl_talismans',[f'talisman_{i}_id' for i in range(1,5)]),
        ('classes','sl_classes',['class_id']))}
    upgrades=_json(raw['weapon_upgrade_levels'],dict,warnings)
    def item(category,source=None,name=None):
        value=_item(game,category,source,name or names.get(category,{}).get(source))
        if value and value['resolution']=='unresolved':warnings.append('unresolved_item')
        return value
    saved_spells=_json(raw['spells'],list,warnings)
    spells=[]
    for value in saved_spells[:20]:
        if type(value) is int or (isinstance(value,str) and value.isdigit() and len(value)<=12):
            spells.append(int(value))
        else:warnings.append('invalid_legacy_value')
    warnings.append('great_rune_not_stored_in_saved_build')
    spell_names=_names(db,'sl_spells',spells[:20],game)
    snapshot={'base_stats':{k:raw[k] if type(raw[k]) is int and 1<=raw[k]<=99 else None for k in STATS},
        'class':item('classes',raw['class_id']),
        'weapons':[{'slot':slot,'item':item('weapons',raw.get(f'{slot}_weapon_id')),
            'affinity':str(raw[f'{slot}_affinity'])[:64] if raw[f'{slot}_affinity'] else None,
            'upgrade':_count(upgrades.get(slot),25),
            'ash_of_war':item('ashes',name=raw[f'{slot}_aow_name']),
            'enkindling':({'affix':str(raw[f'{slot}_enkindle_affix'])[:80],
                'rarity':raw[f'{slot}_enkindle_rarity']} if raw.get(f'{slot}_enkindle_affix') and
                 raw.get(f'{slot}_enkindle_rarity') in ('common','rare','legendary') else None)} for slot in SLOTS],
        'armor':[{'slot':slot,'item':item('armor',raw[f'{slot}_id'])} for slot in ('helm','chest','gauntlet','leg')],
        'talismans':[item('talismans',raw[f'talisman_{i}_id']) for i in range(1,5)],
        'spells':[item('goods',x,spell_names.get(x)) for x in spells[:20] if type(x) is int],
        'spirit_ash':({'item':item('spirits',name=raw['spirit_ash_name']),
            'upgrade':_count(raw['spirit_ash_upgrade'],10)} if raw['spirit_ash_name'] else None),
        'crystal_tears':[item('tears',name=raw[f'tear_{i}_name']) for i in (1,2) if raw[f'tear_{i}_name']],
        'great_rune':None,'major_fortune':item('fortunes',name=raw.get('fortune_name')),
        'minor_fortune':item('fortunes',name=raw.get('minor_fortune_name')),'curios':[],'rune_inventory':[]}
    for name,value in list(_json(raw.get('curio_selections'),dict,warnings).items())[:20]:
        if not isinstance(value,dict):warnings.append('invalid_legacy_value');continue
        index=_count(value.get('effectIndex'),15)
        if index is None or type(value.get('active')) is not bool:
            warnings.append('invalid_legacy_value');continue
        snapshot['curios'].append({'item':item('curios',name=name),'selection_index':index,'active':value['active']})
    for value in _json(raw.get('rune_inventory'),list,warnings)[:100]:
        if not isinstance(value,dict):warnings.append('invalid_legacy_value');continue
        copies=_count(value.get('copies'),99)
        if copies is None or not value.get('name'):warnings.append('invalid_legacy_value');continue
        snapshot['rune_inventory'].append({'item':item('runeforging',name=value['name']),'copies':copies})
    return {'schema':'questlog.alfador-tracker.build.v1',**_build_summary(db,owner,game,raw),
        'game_data_version':data_version(game),'snapshot':snapshot,'warnings':sorted(set(warnings))[:25]}


def _journey_game(row):
    return 'err' if row['game']=='err' or row['game_mode']=='err' else 'elden_ring'


def _journey_summary(db,owner,row):
    game=_journey_game(row)
    return {'id':resource_id(db,owner,'journey',game,row['id']),'game':game,
        'name':str(row['build_name'] or '')[:120], 'revision':revision(dict(row)),
        'updated_at':None, 'status':'completed' if row['ended_at'] is not None else 'active'}


def journeys(db,owner,query):
    game,limit,offset=page_input(owner,'journeys',query)
    where="user_id=:owner AND game IN ('elden_ring','err') AND COALESCE(is_archived,0)!=2"
    if game=='err':where+=" AND (game='err' OR game_mode='err')"
    elif game=='elden_ring':where+=" AND game='elden_ring' AND (game_mode IS NULL OR game_mode!='err')"
    rows=list(db.execute(text('SELECT '+','.join(JOURNEY_COLUMNS)+' FROM sl_collection_sessions WHERE '+where+
        ' ORDER BY id DESC LIMIT :limit OFFSET :offset'),{'owner':owner,'limit':limit+1,'offset':offset}).mappings())
    return {'schema':'questlog.alfador-tracker.journeys.v1', 'items':[_journey_summary(db,owner,r) for r in rows[:limit]],
        'next_cursor':_cursor(owner,'journeys',game,offset+limit) if len(rows)>limit and offset+limit<=10000 else None,
        'observed_at':now_text()}


def _journey(db,owner,public):
    mapping=_resource(db,owner,'journey',public)
    row=db.execute(text('SELECT '+','.join(JOURNEY_COLUMNS)+' FROM sl_collection_sessions WHERE id=:id AND user_id=:owner AND COALESCE(is_archived,0)!=2'),
        {'id':mapping['source_id'],'owner':owner}).mappings().first()
    if not row or _journey_game(row)!=mapping['game']:
        raise TrackerError('not_found',status=404)
    return row


def journey_detail(db,owner,public):
    row=_journey(db,owner,public);summary=_journey_summary(db,owner,row)
    linked=None
    if row['build_id'] is not None:
        exists=db.execute(text(f'SELECT id FROM `{TABLES[summary["game"]]}` WHERE id=:id AND user_id=:owner'),
            {'id':row['build_id'],'owner':owner}).scalar_one_or_none()
        if exists is not None:linked=resource_id(db,owner,'build',summary['game'],exists)
    return {'schema':'questlog.alfador-tracker.journey.v1',**summary,'build_id':linked,
        'started_at':timestamp(row['started_at']),'ended_at':timestamp(row['ended_at']),
        'deaths':_count(row['death_count']), 'elapsed_seconds':_count(row['app_session_sec'] if row['timing_mode']=='app' else row['listener_session_sec']),
        'ng_plus':None, 'is_paused':bool(row['is_paused'])}


def bosses(db,owner,public,query):
    row=_journey(db,owner,public)
    _,limit,offset=page_input(owner,'bosses:'+public,query)
    values=list(db.execute(text('SELECT b.boss_key,b.boss_name,b.is_defeated FROM sl_session_bosses b '
        'JOIN sl_collection_sessions j ON j.id=b.session_id WHERE j.id=:id AND j.user_id=:owner '
        'ORDER BY b.boss_key LIMIT :limit OFFSET :offset'),{'id':row['id'],'owner':owner,'limit':limit+1,'offset':offset}).mappings())
    items=[{'boss_key':str(r['boss_key'])[:200],'name':str(r['boss_name'] or '')[:160],'is_defeated':bool(r['is_defeated'])} for r in values[:limit]]
    return {'schema':'questlog.alfador-tracker.bosses.v1','journey_id':public,
        'revision':revision(items),'items':items,
        'next_cursor':_cursor(owner,'bosses:'+public,'',offset+limit) if len(values)>limit and offset+limit<=10000 else None,
        'observed_at':now_text()}
