"""Manual Tracker build editing; not an AI approval, publish or Journey API."""
import hmac
import json
import re
import time
import html
from functools import lru_cache

from sqlalchemy import text
from . import reads
from .icons import item_icon
from .protocol import TrackerError, exact_fields

CATEGORIES=('weapons','armor','talismans','classes','spells','ashes','spirits','tears',
            'fortunes','curios','runeforging','affinities','enkindling')
ARMOR_SLOTS={'head':'helm','helm':'helm','helmet':'helm','headgear':'helm',
    'chest':'chest','body':'chest','body armor':'chest','arms':'gauntlet','hands':'gauntlet',
    'gauntlets':'gauntlet','gauntlet':'gauntlet','legs':'leg','leg':'leg','leg armor':'leg'}
JSON_FIELDS={'spells':list,'weapon_upgrade_levels':dict,'curio_selections':dict,'rune_inventory':list}


def _source_rows(game,category):
    from app.questlog_web.views_er_err_catalog import catalog_rows
    return catalog_rows(game,category)


def _records(db,game,category):
    if game not in reads.TABLES or category not in CATEGORIES:raise TrackerError('invalid_request')
    if category=='spells':
        sql="SELECT id,name,fp_cost,slots_required AS memory_slots,int_requirement,fai_requirement,arc_requirement FROM sl_spells WHERE game='elden_ring'"
        if game=='err':sql+=" UNION ALL SELECT id+10000,name,fp_cost,slots_used,int_req,fai_req,arc_req FROM sl_err_spells WHERE is_new_to_err=1"
        source=[dict(r) for r in db.execute(text(sql)).mappings()]
    elif category in ('weapons','classes'):
        table={'weapons':'sl_weapons','classes':'sl_classes'}[category]
        columns='id,name' if category=='weapons' else 'id,name,starting_level,'+','.join(reads.STATS)
        source=[dict(r) for r in db.execute(text(f'SELECT {columns} FROM {table} WHERE game=:game'),{'game':game}).mappings()]
        if category=='weapons':
            current={r['name'].casefold():r for r in _source_rows(game,category)}
            source=[{**current[r['name'].casefold()],**r} for r in source if r['name'].casefold() in current]
        else:
            from app.questlog_web import views_pages as site
            for record in source:
                profile=site._sl_class_minimum_profile(db,game,record['id'])
                if profile:record.update(starting_level=profile['level'],**{key:profile[key] for key in reads.STATS})
    else:source=_source_rows(game,category)
    rows=[]
    for r in source:
        name=r.get('name')
        if not name:continue
        if category in ('armor','talismans'):value=r.get('regulation_id')
        elif category in ('weapons','classes','spells'):value=r.get('id')
        else:value=name
        if value is None:continue
        record={'id':str(r.get('stable_id') or reads.revision({'game':game,'category':category,'value':value})),
            'selection_value':value,'name':str(name),'category':category,
            'slot':ARMOR_SLOTS.get(str(r.get('type') or '').casefold()) if category=='armor' else None,
            'icon_url':item_icon(game,category,name,reference=r.get('image_url') or r.get('icon_url')),
            'details':{key:r[key] for key in ('description','caption','effect','weight','requirements','base_attack','scaling',
                'weapon_type','max_upgrade','choices','max_forge_level','rune_category','fp_cost','memory_slots',
                'int_requirement','fai_requirement','arc_requirement','starting_level',*reads.STATS) if key in r}}
        if category=='weapons':
            from app.questlog_web import views_pages as site
            variants=(site._current_err_weapon_variants(name) if game=='err' else site._current_vanilla_weapon_variants(name)) or {}
            record['details']['affinities']={key:{'max_upgrade':v.get('max_upgrade')} for key,v in variants.items()}
        rows.append(record)
    return rows


def picker(db,query):
    exact_fields(query,{'game','category','q','slot','limit','offset'},{'game','category'})
    game,category=query['game'],query['category']
    if game not in reads.TABLES or category not in CATEGORIES:raise TrackerError('invalid_request')
    try:
        limit=int(query.get('limit','25'));offset=int(query.get('offset','0'))
    except ValueError:raise TrackerError('invalid_request') from None
    if not 1<=limit<=50 or not 0<=offset<=10000 or len(query.get('q',''))>100:raise TrackerError('invalid_request')
    slot=query.get('slot','')
    if slot and slot not in (*reads.SLOTS,'helm','chest','gauntlet','leg'):raise TrackerError('invalid_request')
    if slot and ((category=='weapons' and slot not in reads.SLOTS) or (category=='armor' and slot in reads.SLOTS) or category not in ('weapons','armor')):raise TrackerError('invalid_request')
    terms=query.get('q','').casefold().split()
    rows=[r for r in _records(db,game,category) if (not slot or category!='armor' or r['slot']==slot)
          and all(term in r['name'].casefold() for term in terms)]
    rows.sort(key=lambda r:(r['name'].casefold(),str(r['selection_value'])))
    return {'schema':'questlog.alfador-tracker.catalog.v1','game':game,'category':category,
        'game_data_version':reads.data_version(game),'items':rows[offset:offset+limit],
        'limit':limit,'offset':offset,'total':len(rows),'next_offset':offset+limit if offset+limit<len(rows) else None}


def _load(db,owner,public,lock=False):
    resource=reads._resource(db,owner,'build',public)
    suffix=' FOR UPDATE' if lock and db.bind.dialect.name!='sqlite' else ''
    row=db.execute(text(f'SELECT * FROM {reads.TABLES[resource["game"]]} WHERE id=:id AND user_id=:owner'+suffix),
                   {'id':resource['source_id'],'owner':owner}).mappings().first()
    if not row:raise TrackerError('not_found',status=404)
    return resource,dict(row)


def _snapshot(row,game):
    from app.questlog_web.soulslike_build_history import snapshot_from_row
    for field,kind in JSON_FIELDS.items():
        raw=row.get(field)
        if raw in (None,''):continue
        try:
            decoded=json.loads(raw,parse_constant=lambda _: (_ for _ in ()).throw(ValueError())) if isinstance(raw,str) else raw
            if not isinstance(decoded,kind):raise ValueError()
            if field=='curio_selections' and any(
                not isinstance(entry,dict) or not {'effectIndex','active'}<=set(entry)
                or type(entry.get('effectIndex')) is not int
                or type(entry.get('active')) is not bool
                for entry in decoded.values()
            ):
                raise ValueError()
            if field=='rune_inventory' and any(not isinstance(entry,dict) or not isinstance(entry.get('name'),str) for entry in decoded):raise ValueError()
            json.dumps(decoded,allow_nan=False)
        except (ValueError,TypeError,RecursionError):
            raise TrackerError('legacy_build_requires_review','A stored build collection needs repair before editing; no data was discarded.',409) from None
    value=snapshot_from_row(row,game)
    value.pop('is_public')  # Publishing is a separate authority.
    for field in ('name','description'):value[field]=html.unescape(value[field])
    for field in (*reads.STATS,'class_id','total_level','spirit_ash_upgrade','scadutree_level',
                  *(slot+'_weapon_id' for slot in reads.SLOTS),'helm_id','chest_id','gauntlet_id','leg_id',
                  *(f'talisman_{i}_id' for i in range(1,5))):
        if isinstance(value[field],str) and re.fullmatch(r'\d{1,12}',value[field]):value[field]=int(value[field])
    return value


def _revision(public,game,row):
    return reads.revision({'id':public,'game':game,'data_version':reads.data_version(game),
        'build':_snapshot(row,game),'updated_at':str(row.get('updated_at')),'is_public':bool(row.get('is_public'))})


def editor(db,owner,public):
    resource,row=_load(db,owner,public);game=resource['game'];value=_snapshot(row,game)
    hydrated=[];warnings=['great_rune_not_stored_in_saved_build']
    selections={**{f'{s}_weapon_id':'weapons' for s in reads.SLOTS},
        **{s+'_id':'armor' for s in ('helm','chest','gauntlet','leg')},
        **{f'talisman_{i}_id':'talismans' for i in range(1,5)},'class_id':'classes',
        'spirit_ash_name':'spirits','tear_1_name':'tears','tear_2_name':'tears',
        'fortune_name':'fortunes','minor_fortune_name':'fortunes'}
    cache={}
    for field,category in selections.items():
        selection=value.get(field)
        if selection is None:continue
        if category not in cache:cache[category]=_records(db,game,category)
        record=next((r for r in cache[category] if r['selection_value']==selection),None)
        if record is None and category in ('armor','talismans') and type(selection) is int:
            table={'armor':'sl_armor','talismans':'sl_talismans'}[category]
            catalog_game='elden_ring' if category=='armor' else game
            legacy=db.execute(text(f'SELECT name FROM {table} WHERE game=:game AND id=:id'),{'game':catalog_game,'id':selection}).scalar_one_or_none()
            candidates=[r for r in cache[category] if legacy and r['name'].casefold()==legacy.casefold()]
            if len(candidates)==1:
                record=candidates[0];value[field]=record['selection_value'];warnings.append('legacy_item_ids_normalized')
        hydrated.append({'field':field,'resolution':'resolved' if record else 'unresolved','item':record})
    for selection in value['spells']:
        if 'spells' not in cache:cache['spells']=_records(db,game,'spells')
        record=next((r for r in cache['spells'] if r['selection_value']==selection),None)
        hydrated.append({'field':'spells','resolution':'resolved' if record else 'unresolved','item':record})
    for slot in reads.SLOTS:
        name=value.get(slot+'_aow_name')
        if name:
            hydrated.append({'field':slot+'_aow_name','resolution':'named',
                'item':{'name':name,'icon_url':item_icon(game,'ashes',name)}})
    for category,selection_list in (('curios',value.get('curio_selections',{})),('runeforging',[r.get('name') for r in value.get('rune_inventory',[])])):
        for name in selection_list:
            if category not in cache:cache[category]=_records(db,game,category)
            record=next((r for r in cache[category] if r['selection_value']==name),None)
            hydrated.append({'field':category,'resolution':'resolved' if record else 'unresolved','item':record})
    return {'schema':'questlog.alfador-tracker.build-editor.v1','id':public,'game':game,
        'game_data_version':reads.data_version(game),'revision':_revision(public,game,row),
        'build':value,'items':hydrated,'warnings':sorted(set(warnings)),'read_only':{'is_public':bool(row.get('is_public'))},
        'updated_at':reads.timestamp(row.get('updated_at'))}


def _invalid(message):
    raise TrackerError('invalid_build',str(message)[:240],422)


@lru_cache(maxsize=2)
def _talisman_groups(game):
    from app.questlog_web.er_err_regulation_release import category_payload
    return {str(r.get('name') or '').casefold():int((r.get('fields') or {}).get('accessoryGroup') or 0)
            for r in category_payload('err' if game=='err' else 'er','talisman').get('rows',[])}


def validate(db,game,value,expected_keys):
    if not isinstance(value,dict):_invalid('A complete build object is required.')
    exact_fields(value,expected_keys,expected_keys)
    for field,bound in (('name',200),('description',1000)):
        if not isinstance(value[field],str) or len(value[field])>bound or any(ord(c)<32 and c not in '\n\t' for c in value[field]):_invalid('Invalid build text.')
    if not value['name'].strip():_invalid('A build name is required.')
    for stat in reads.STATS:
        if type(value[stat]) is not int or not 1<=value[stat]<=99:_invalid('Attributes must be integers from1 to99.')
    for field,maximum in (('total_level',200 if game=='err' else 713),('spirit_ash_upgrade',10),('scadutree_level',20)):
        if type(value[field]) is not int or not (1 if field=='total_level' else 0)<=value[field]<=maximum:_invalid('Invalid level.')
    if type(value['level_override_enabled']) is not bool or value['playstyle_tag'] not in ('pve','pvp','boss_rush','challenge','beginner'):_invalid('Invalid build option.')
    cache={}
    def choose(category,selection):
        if category not in cache:cache[category]=_records(db,game,category)
        found=next((r for r in cache[category] if type(selection) is type(r['selection_value']) and r['selection_value']==selection),None)
        if found is None:_invalid('An item is not in this game catalog.')
        return found
    for field in ('spells','weapon_upgrade_levels',*(('curio_selections','rune_inventory') if game=='err' else ())):
        if not isinstance(value[field],JSON_FIELDS[field]):_invalid('Invalid build collection.')
    if len(value['spells'])>20 or len(set(map(str,value['spells'])))!=len(value['spells']):_invalid('Invalid spell selection.')
    for selection in value['spells']:choose('spells',selection)
    for field,slot in (('helm_id','helm'),('chest_id','chest'),('gauntlet_id','gauntlet'),('leg_id','leg')):
        if value[field] is not None and choose('armor',value[field])['slot']!=slot:_invalid('Armor does not match its slot.')
    talismans=[]
    for i in range(1,5):
        if value[f'talisman_{i}_id'] is not None:talismans.append(choose('talismans',value[f'talisman_{i}_id']))
    if len({r['selection_value'] for r in talismans})!=len(talismans):_invalid('Duplicate talismans are not allowed.')
    groups=[_talisman_groups(game).get(r['name'].casefold(),0) for r in talismans]
    groups=[g for g in groups if g]
    if len(set(groups))!=len(groups):_invalid('Talismans from the same exclusive family cannot be equipped together.')
    from app.questlog_web import views_pages as site
    if value['class_id'] is not None:
        choose('classes',value['class_id'])
        if site._sl_validate_build_starting_stats(db,game,value['class_id'],{k:value[k] for k in reads.STATS}):_invalid('Attributes are below the selected class minimum.')
        profile=site._sl_class_minimum_profile(db,game,value['class_id'])
        if profile and not value['level_override_enabled'] and value['total_level']!=profile['level']+sum(value[k]-profile[k] for k in reads.STATS):_invalid('Rune level does not match base attributes and starting class.')
    upgrades=value['weapon_upgrade_levels']
    exact_fields(upgrades,set(reads.SLOTS))
    for slot in reads.SLOTS:
        weapon=value[slot+'_weapon_id']
        if weapon is not None:choose('weapons',weapon)
        for suffix in ('_aow_name','_affinity'):
            selected=value[slot+suffix]
            if selected is not None and (not isinstance(selected,str) or len(selected)>200):_invalid('Invalid weapon option.')
        if slot in upgrades and (type(upgrades[slot]) is not int or not 0<=upgrades[slot]<=25):_invalid('Invalid weapon upgrade.')
        if weapon is None and (value[slot+'_aow_name'] or value[slot+'_affinity'] or upgrades.get(slot,0)):_invalid('Weapon options require an equipped weapon.')
        if weapon is not None:
            name=choose('weapons',weapon)['name']
            variants=(site._current_err_weapon_variants(name) if game=='err' else site._current_vanilla_weapon_variants(name)) or {}
            affinity=value[slot+'_affinity'] or 'Standard'
            if affinity not in variants:_invalid('Affinity is not supported by this weapon.')
            maximum=variants[affinity].get('max_upgrade')
            if maximum is None or upgrades.get(slot,0)>maximum:_invalid('Upgrade exceeds this weapon path.')
    for field,category in (('spirit_ash_name','spirits'),('tear_1_name','tears'),('tear_2_name','tears')):
        if value[field] is not None:choose(category,value[field])
    if game=='err':
        for field in ('fortune_name','minor_fortune_name'):
            if value[field] is not None:choose('fortunes',value[field])
        if len(value['curio_selections'])>50 or len(value['rune_inventory'])>100:_invalid('Build collection limit exceeded.')
        for name,selection in value['curio_selections'].items():
            definition=choose('curios',name)
            if not isinstance(selection,dict) or set(selection)-{'effectIndex','active','collapsed'} or not {'effectIndex','active'}<=set(selection) or type(selection['effectIndex']) is not int or not 0<=selection['effectIndex']<len(definition['details'].get('choices') or []) or type(selection['active']) is not bool or ('collapsed' in selection and type(selection['collapsed']) is not bool):_invalid('Invalid Curio selection.')
        normalized=[];seen=set()
        for rune in value['rune_inventory']:
            if not isinstance(rune,dict) or 'name' not in rune or type(rune.get('copies')) is not int:_invalid('Invalid rune inventory.')
            exact_fields(rune,{'name','copies','category','effect','max_copies'},{'name','copies'})
            definition=choose('runeforging',rune['name'])['details'];maximum=definition.get('max_forge_level')
            if rune['name'] in seen or type(maximum) is not int or not 0<=rune['copies']<=maximum:_invalid('Invalid rune copies.')
            seen.add(rune['name']);normalized.append({'name':rune['name'],'copies':rune['copies'],
                'category':definition.get('rune_category',''),'effect':definition.get('effect',''),'max_copies':maximum})
        value={**value,'rune_inventory':normalized}
    enkindling=site._build_enkindling_save_data(value,game,db=db)
    if game=='err':
        for slot in reads.SLOTS:
            affix=value[slot+'_enkindle_affix'];rarity=value[slot+'_enkindle_rarity']
            if affix is None and rarity is None:continue
            if (affix,rarity)!=site._sanitize_enkindling(value[slot+'_aow_name'],affix,rarity,db=db):_invalid('Invalid Enkindling selection.')
    error=site._validate_weapon_aow_loadout(value,game,enkindling,db)
    if error:_invalid(error)
    return value


def save(db,owner,public,data):
    exact_fields(data,{'game','expected_revision','build'},{'game','expected_revision','build'})
    if not isinstance(data['expected_revision'],str) or not re.fullmatch('[a-f0-9]{64}',data['expected_revision']):raise TrackerError('invalid_request')
    resource,row=_load(db,owner,public,lock=True);game=resource['game']
    if data['game']!=game:raise TrackerError('game_mismatch',status=409)
    if not hmac.compare_digest(data['expected_revision'],_revision(public,game,row)):raise TrackerError('revision_conflict','Reload the build before saving; newer edits were not overwritten.',409)
    editable_fields = tuple(_snapshot(row, game))
    value=validate(db,game,data['build'],set(editable_fields))
    from app.questlog_web.helpers import sanitize_text
    stored_text={field:sanitize_text(value[field],bound+1) for field,bound in (('name',200),('description',1000))}
    if any(len(stored_text[field])>bound for field,bound in (('name',200),('description',1000))):_invalid('Escaped build text exceeds storage limits.')
    if db.execute(text(f'SELECT id FROM {reads.TABLES[game]} WHERE user_id=:owner AND name=:name AND id<>:id'),
                  {'owner':owner,'name':stored_text['name'],'id':row['id']}).first():raise TrackerError('name_conflict',status=409)
    from app.questlog_web.soulslike_build_history import record_snapshot, snapshot_from_row
    now=max(int(time.time()),int(row.get('updated_at') or 0)+1)
    record_snapshot(db,game,row['id'],snapshot_from_row(row,game),int(row.get('updated_at') or now),reason='imported')
    params={key:json.dumps(val,separators=(',',':')) if key in JSON_FIELDS else val for key,val in value.items()}
    params.update(stored_text)
    assignments=','.join('`'+key+'`=:'+key for key in editable_fields)
    result=db.execute(text(f'UPDATE {reads.TABLES[game]} SET '+assignments+',updated_at=:changed WHERE id=:source AND user_id=:owner AND (updated_at=:previous OR (updated_at IS NULL AND :previous IS NULL))'),
        {**params,'changed':now,'source':row['id'],'owner':owner,'previous':row['updated_at']})
    if result.rowcount!=1:raise TrackerError('revision_conflict',status=409)
    updated={**row,**params,'updated_at':now}
    version,_=record_snapshot(db,game,row['id'],snapshot_from_row(updated,game),now,reason='tracker_manual')
    response=editor(db,owner,public);response['history_version']=version
    return response
