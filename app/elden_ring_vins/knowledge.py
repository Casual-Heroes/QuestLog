"""Player projections of the pinned Vins data; never ER/ERR fallback records."""
from functools import lru_cache
import hashlib
import re

from .supplements import bank_rows, supplement

ATTRIBUTES=('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')


def player_row(category,identity,name,description='',**values):
    stable='erv:'+identity
    route=hashlib.sha256(stable.encode()).hexdigest()[:24]
    return {'game':'erv','version':'1.9.1','stable_id':stable,'id':identity.rsplit(':',1)[-1],
        'type':category,'catalog_entity_type':category,'name':name,'description':description,
        'detail_url':'/soulslike/database/elden-ring-vins/'+category+'/'+route+'/',
        'route_id':route,'location_count':0,'requirements':{},'regulation_verified':True,**values}


@lru_cache(maxsize=1)
def goods_records():
    from .release import stored_records,stored_record
    return {int(r['stable_id'].rsplit(':',1)[1]):{**stored_record(r['stable_id']),
        'icon_url':r.get('icon_url'),'original_detail_url':r['detail_url']}
        for r in stored_records('goods')}


def _description(item):
    return item.get('description') or item.get('effect_description') or item.get('caption') or ''


def _item_fields(item):
    return {key:item.get(key) for key in ('location_records','map_area_locations','acquisitions','non_map_acquisitions',
        'location_resolution','icon_id','icon_url','original_detail_url')}


@lru_cache(maxsize=1)
def magic_rows():
    result=[];goods=goods_records()
    for raw in bank_rows('Magic'):
        fields=raw['fields'];identity=raw['id'];item=goods.get(identity)
        source_label=raw.get('name') or ''
        # Preserve all rows in the raw Magic bank, but do not publish NPC attack
        # implementations or blank internal rows as equipable player spells.
        if re.search(r'\[NPC\s*:',source_label,re.I):continue
        source_name=re.sub(r'^\d+\s*','',source_label).strip()
        tagged=bool(re.match(r'^\[(?:Sorcery|Sor|Incantation|Miracle)\]',source_name))
        source_name=re.sub(r'^\[(?:Sorcery|Sor|Incantation|Miracle)\]\s*','',source_name)
        if not source_name or not (tagged or item and source_name.casefold()==item['name'].casefold()):continue
        # IDs must agree AND the independently supplied label must agree. An ID
        # collision is not authority to attach another item's acquisition data.
        linked=bool(item and source_name.casefold()==item['name'].casefold())
        label=item['name'] if linked else source_name or 'Spell '+str(identity)
        kind={0:'Sorcery',1:'Incantation'}.get(fields.get('ezStateBehaviorType'),'Magic')
        row=player_row('spells','spell:'+str(identity),label,_description(item) if linked else '',
            id=identity,magic_id=identity,spell_type=kind,school='',
            requirements={'int':fields.get('requirementIntellect'),'fai':fields.get('requirementFaith'),'arc':fields.get('requirementLuck')},
            fp_cost=fields.get('mp'),stamina_cost=fields.get('stamina'),slots=fields.get('slotLength'),
            charged_fp_cost=fields.get('mp_charge'),charged_stamina_cost=fields.get('stamina_charge'),
            source_rows={'Magic':identity},param=fields,source_label=raw.get('name'),
            acquisition_status='matched_source_item' if linked else 'unresolved',
            reference_targets=[{'category':fields.get('refCategory'+str(i)),'row_id':fields['refId'+str(i)]}
                for i in range(1,11) if type(fields.get('refId'+str(i))) is int and fields['refId'+str(i)]>=0],
            calculation_support=False,
            player_facing=True,
            limitations=['Casting cost and requirements are decoded values; spell damage needs a validated attack/catalyst/target calculation.'],
            **(_item_fields(item) if linked else {}))
        row['magic_type']=kind
        result.append(row)
    return result


def _goods_category(category,types):
    result=[]
    for identity,item in goods_records().items():
        fields=item.get('param') or {}
        if fields.get('goodsType') not in types:continue
        result.append(player_row(category,('tear:' if category=='tears' else 'spirit:')+str(identity),
            item['name'],_description(item),id=identity,param=fields,source_rows={'EquipParamGoods':identity},
            effect=_description(item),summon_type='Spirit Ash' if category=='spirits' else None,
            fp_cost=fields.get('consumeMP') if fields.get('consumeMP',-1)>=0 else None,
            hp_cost=fields.get('consumeHP') if fields.get('consumeHP',-1)>0 else None,
            source_item_id=identity,source_item_stable_id=item['stable_id'],
            location_count=len(item.get('location_records') or []),calculation_support=False,
            **_item_fields(item)))
    return result


@lru_cache(maxsize=1)
def tear_rows():return _goods_category('tears',{10})


@lru_cache(maxsize=1)
def spirit_rows():return _goods_category('spirits',{7,8})


@lru_cache(maxsize=1)
def class_rows():
    from .param_decode import class_rows as menus,decoded_row
    from .release import stored_records
    stat_fields=dict(zip(ATTRIBUTES,('baseVit','baseWil','baseEnd','baseStr','baseDex','baseMag','baseFai','baseLuc')))
    categories={category:{int(r['stable_id'].rsplit(':',1)[1]):r for r in stored_records(category)}
        for category in ('weapons','armor','talismans','goods','ashes')}
    for category in ('weapons','armor','talismans'):
        categories[category].update({r['id']:r for r in starting_item_rows(category)})
    from .calculator import weapon_variants,STARTING_WEAPON_FIELDS
    variants={v['weapon_id']:(base,v['affinity']) for base,rows in weapon_variants().items() for v in rows.values()}
    slots={
        'rh1':('weapons','equip_Wep_Right'),'rh2':('weapons','equip_Subwep_Right'),'rh3':('weapons','equip_Subwep_Right3'),
        'lh1':('weapons','equip_Wep_Left'),'lh2':('weapons','equip_Subwep_Left'),'lh3':('weapons','equip_Subwep_Left3'),
        'helm':('armor','equip_Helm'),'chest':('armor','equip_Armer'),
        'gauntlets':('armor','equip_Gaunt'),'legs':('armor','equip_Leg'),
        **{'talisman'+str(i):('talismans','equip_Accessory0'+str(i)) for i in range(1,5)}}
    result=[]
    for menu in menus():
        if menu['join_status']!='resolved':continue  # CNT entries have no startup rows.
        start=decoded_row('CharaInitParam',menu['chr_init_id']);origin=decoded_row('CharaInitParam',menu['origin_chr_init_id'])
        fields=start['fields'];origin_fields=origin['fields'];equipment=[]
        for slot,(category,field) in slots.items():
            identity=fields.get(field,-1)
            if identity<0:continue
            selected_identity=identity;custom=None;upgrade=0;gem_id=None
            if category=='weapons' and fields.get(STARTING_WEAPON_FIELDS[slot][1])==1:
                custom=decoded_row('EquipParamCustomWeapon',identity)
                if custom:
                    selected_identity=custom['fields']['baseWepId']
                    upgrade=custom['fields']['reinforceLv'];gem_id=custom['fields']['gemId']
            item=categories[category].get(selected_identity)
            affinity=None
            if item is None and category=='weapons' and selected_identity in variants:
                base,affinity=variants[selected_identity];item=categories[category].get(base)
            equipment.append({'slot':slot,'source_row_id':identity,'stable_id':item['stable_id'] if item else None,
                'name':item['name'] if item else None,'detail_url':item['detail_url'] if item else None,
                'affinity':affinity,'upgrade_level':upgrade,'source_gem_id':gem_id,
                'source_gem':({key:categories['ashes'][gem_id].get(key) for key in ('name','stable_id','detail_url')}
                    if gem_id in categories['ashes'] else None),
                'skill_application_scope':'reference_only_not_applied_by_equipment_workspace' if custom and gem_id is not None and gem_id>=0 else None,
                'source_kind':'EquipParamCustomWeapon' if custom else category,
                'status':'resolved' if item else 'unresolved'})
        # Raw row names are editor metadata, not the supplied localized menu.
        # Some Vins menu joins deliberately point at differently named classes.
        label='Class '+str(menu['menu_id'])
        if menu.get('raw_name') and not menu['raw_name'].startswith('_'):label+=' · '+menu['raw_name']+' (source label)'
        from .localization import class_text
        text=class_text(menu['menu_id'])
        result.append(player_row('classes','class:'+str(menu['menu_id']),text['name'] if text else label,
            text['description'] if text else 'Vins starting attributes and equipment. Localized class name has not been supplied.',
            id=menu['menu_id'],level=fields['soulLv'],soul_level=fields['soulLv'],
            **{stat:fields[key] for stat,key in stat_fields.items()},
            minimum_stats={stat:origin_fields[key] for stat,key in stat_fields.items()},
            starting_equipment=equipment,starting_spells=[fields['equip_Spell_0'+str(i)] for i in range(1,8) if fields['equip_Spell_0'+str(i)]>=0],
            source_rows={'BaseChrSelectMenuParam':menu['menu_id'],'CharaInitParam':menu['chr_init_id'],
                'originCharaInitParam':menu['origin_chr_init_id']},
            name_status='verified_localized' if text else 'localized_name_unavailable',localization=text,
            raw_menu_name=menu.get('raw_name'),text_id=menu['text_id'],
            playability_status=menu['playability_status'],param=fields))
    return result


@lru_cache(maxsize=1)
def affinity_rows():
    from .calculator import weapon_variants
    by_name={}
    for weapon_id,variants in weapon_variants().items():
        for variant in variants.values():
            name=variant['affinity']
            row=by_name.setdefault(name,player_row('affinities','affinity:'+hashlib.sha256(name.encode()).hexdigest()[:16],name,
                'Verified Vins weapon variants for this upgrade path.',weapon_ids=[],weapon_count=0,
                effect='Effects and scaling vary by weapon. Compare the selected weapon at your attributes.'))
            row['weapon_ids'].append(weapon_id)
    for row in by_name.values():row['weapon_count']=len(row['weapon_ids'])
    return sorted(by_name.values(),key=lambda r:r['name'])


def extra_records(category=None):
    providers={'classes':class_rows,'spells':magic_rows,'spirits':spirit_rows,'tears':tear_rows,'affinities':affinity_rows,
        **{key:(lambda category=key:starting_item_rows(category)) for key in ('weapons','armor','talismans')}}
    if category is not None:return providers[category]() if category in providers else []
    return [row for provider in providers.values() for row in provider()]


@lru_cache(maxsize=3)
def starting_item_rows(category):
    from .release import stored_records
    from .calculator import weapon_relationships
    from .param_decode import class_rows as menus,decoded_row
    existing={r['stable_id'] for r in stored_records(category)};result=[]
    if category=='weapons':
        for identity,relationship in weapon_relationships().items():
            if relationship['stable_id'] in existing:continue
            from .supplements import bank_row
            raw=bank_row('EquipParamWeapon',identity);f=raw['fields']
            result.append(player_row(category,'weapon:'+str(identity),relationship['name'],
                'Weapon explicitly referenced by a Vins starting loadout; other acquisition evidence is not supplied.',
                id=identity,param=f,weight=f.get('weight'),weapon_type=f.get('wepType'),
                requirements={key:f.get(field) for key,field in (('strength','properStrength'),('dexterity','properAgility'),
                    ('intelligence','properMagic'),('faith','properFaith'),('arcane','properLuck'))},
                name_status='raw_regulation_label',source_scope='explicit_starting_class_equipment',
                location_records=[],acquisitions=[]))
        from .localization import localize_item
        return [localize_item(row) for row in result]
    table='EquipParamProtector' if category=='armor' else 'EquipParamAccessory'
    prefix='armor:' if category=='armor' else 'talisman:'
    for menu in menus():
        if menu['join_status']!='resolved':continue
        f=decoded_row('CharaInitParam',menu['chr_init_id'])['fields']
        for slot,field in ({'head':'equip_Helm','body':'equip_Armer','arms':'equip_Gaunt','legs':'equip_Leg'} if category=='armor' else
                           {str(i):'equip_Accessory0'+str(i) for i in range(1,5)}).items():
            identity=f.get(field,-1);stable='erv:'+prefix+str(identity)
            if identity<0 or stable in existing:continue
            existing.add(stable)
            try:raw=decoded_row(table,identity)
            except ValueError:raw=None
            if raw is None:continue
            values=raw['fields'];label=raw['raw_name'] or ('Armor ' if category=='armor' else 'Talisman ')+str(identity)
            item=player_row(category,prefix+str(identity),label,
                'Equipment explicitly referenced by a Vins starting loadout; localized text and other acquisition evidence are not supplied.',
                id=identity,param=values,weight=values.get('weight'),slot=slot,
                poise=round(values['toughnessCorrectRate']*100,2) if 'toughnessCorrectRate' in values else None,
                name_status='raw_regulation_label',source_scope='explicit_starting_class_equipment',
                location_records=[],acquisitions=[],source_rows={table:identity})
            if category=='armor':
                item['calculated']={'damage_negation_percent':{channel:round((1-values[field])*100,3) for channel,field in (
                    ('physical','neutralDamageCutRate'),('slash','slashDamageCutRate'),('strike','blowDamageCutRate'),('pierce','thrustDamageCutRate'),
                    ('magic','magicDamageCutRate'),('fire','fireDamageCutRate'),('lightning','thunderDamageCutRate'),('holy','darkDamageCutRate')) if field in values},
                    'resistances':{key:values[field] for key,field in (('poison','resistPoison'),('scarlet_rot','resistDisease'),('bleed','resistBlood'),('frost','resistFreeze')) if field in values}}
            result.append(item)
    from .localization import localize_item
    return [localize_item(row) for row in result]


def enrich_record(row):
    if row.get('acquisitions') or row.get('source_scope')=='explicit_starting_class_equipment':
        from .acquisitions import acquisition_details,acquisition_summary
        details=acquisition_details(row)
        row={**row,'acquisition_details':details,**acquisition_summary(row,details=details)}
    if row['stable_id'].startswith('erv:gem:'):
        from .presentation import ash_profile
        row={**row,'skill_details':ash_profile(row)}
    if row['stable_id'].startswith('erv:boss:'):
        from .encounters import encounter_evidence
        evidence=encounter_evidence(row['stable_id'])
        return {**row,'base_combat_phases':evidence['phases'],'encounter_evidence':evidence}
    if row['stable_id'].startswith('erv:weapon:'):
        from .calculator import analyze_weapon,weapon_variants
        identity=int(row['stable_id'].rsplit(':',1)[1])
        return {**row,'reference_calculation':analyze_weapon(identity,0,{}),
            'affinity_variants':list(weapon_variants()[identity].values())}
    return row
