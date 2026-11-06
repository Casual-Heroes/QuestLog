"""Vins adapters for the existing ER/ERR database and equipment components."""
from collections import Counter
from functools import lru_cache
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET
from urllib.parse import urlencode
from .release import CATEGORIES, records, record
from .calculator import analyze_weapon, weapon_relationships

ROOT_URL='/soulslike/database/elden-ring-vins/'
SHORT={'strength':'str','dexterity':'dex','intelligence':'int','faith':'fai','arcane':'arc'}
SECTIONS={
 'weapons':('Weapons','fa-shield-halved','Compare weapon attacks, requirements, scaling and upgrade progress.'),
 'armor':('Armor','fa-shirt','Review defenses, resistance, poise and equipment weight.'),
 'talismans':('Talismans','fa-gem','Find equipment effects and prepare your loadout.'),
 'ashes':('Ashes of War','fa-wand-sparkles','Browse the supplied weapon skills and compatibility references.'),
 'goods':('Items & Goods','fa-box-open','Consumables, materials and other supplied item records.'),
 'bosses':('Bosses','fa-skull','Explore encounters, phase profiles and base combat evidence.'),
 'npcs':('NPCs','fa-users','Find characters, dialogue and verified placements.'),
}


@lru_cache(maxsize=8)
def catalog_rows(category):
    if category not in CATEGORIES:raise ValueError('Unknown Vins category')
    result=[]
    for source in records(category):
        data=record(source['stable_id']);param=data.get('param') or {}
        row={**source,'id':data.get('id'),'image_url':source.get('icon_url') or '',
             'effect':source.get('description') or '', 'detail_url':source['detail_url'],
             'requirements':{SHORT.get(k,k):v for k,v in (source.get('requirements') or {}).items()},
             'location_summary':('Verified placements available' if source['location_count'] else 'See acquisition details'),
             'regulation_verified':True}
        if category=='weapons':
            from app.questlog_web.soulslike_database_release import _BOSS_WEAPON_TYPE_LABELS
            identity=int(source['stable_id'].rsplit(':',1)[1]);relationship=weapon_relationships()[identity]
            maximum=max(relationship['reinforce_row_ids'])-relationship['reinforce_type_id']
            calc=analyze_weapon(identity,0,{})
            row.update(type=_BOSS_WEAPON_TYPE_LABELS.get(data.get('weapon_type'),'Weapon'),
                damage={key:calc['elements'][channel]['base_param'] for key,channel in (('phy','physical'),('mag','magic'),('fir','fire'),('lit','lightning'),('hol','holy'))},
                max_upgrade=maximum,is_somber=maximum==10,available_affinities=['Standard'],
                special=(data.get('skill') or {}).get('name') or '',critical=param.get('throwAtkRate'),
                scaling={},native_status_verified=False,innate_statuses=[],reference_calculation=calc,
                upgrades=[value-relationship['reinforce_type_id'] for value in relationship['reinforce_row_ids']])
        elif category=='armor':
            computed=data.get('calculated') or {}
            row.update(type=data.get('slot') or 'Armor',poise=data.get('poise'),
                defense=computed.get('damage_negation_percent') or {},resistances=computed.get('resistances') or {})
        elif category=='bosses':
            from .boss_contracts import phases_for
            phases=phases_for(source['stable_id'])
            first=phases[0] if phases else {};defenses={v['name'].lower():v['value'] for v in first.get('defenses',[])}
            negation={v['name'].lower():v['value'] for v in first.get('negation',[])}
            row.update(tier='boss',tier_label='Base phase profile',combat_verified=bool(phases),
                combat={'hp':first.get('hp'),'defense':defenses.get('physical'),
                        'stance':first.get('stance'),'stance_verified':first.get('stance') is not None,
                        'status_resistance':first.get('status_resistance') or {},
                        'damage_negation':negation,'phases':len(phases),'phase_profiles':[]},
                location='See encounter placements',region='',combat_profile_note='Before resident and event effects',
                boss_key=source['stable_id'],vins_base_phases=phases)
        elif category=='ashes':row.update(description=row['effect'],affinity='Native',fp_cost=None,aow_id=data.get('id'))
        result.append(row)
    return result


def database(request, category=None):
    from app.questlog_web.database_navigation import database_category_groups
    from app.questlog_web.soulslike_database_release import _SOULSLIKE_DATABASE_GAME_OPTIONS
    category=category or request.GET.get('category') or 'overview'
    if category not in {'overview',*CATEGORIES}:raise Http404('Unknown Vins category')
    counts=Counter(row['type'] for row in records())
    navigation=[{'key':'overview','label':'Overview','href':ROOT_URL}]+[
        {'key':key,'label':value[0],'href':ROOT_URL+key+'/'} for key,value in SECTIONS.items()]
    options=list(_SOULSLIKE_DATABASE_GAME_OPTIONS)
    if not any(row['key']=='erv' for row in options):options.insert(2,{'key':'erv','label':'Elden Ring Vins'})
    response=render(request,'questlog_web/soulslike_database.html',{
        'web_user':request.web_user,'active_page':'soulslike_database','database_game':'erv',
        'database_game_label':'Elden Ring Vins','database_category':category,
        'database_categories':navigation,'database_category_groups':database_category_groups(navigation,category),
        'database_sections':[{'key':key,'label':value[0],'icon':value[1],'description':value[2],
                              'count':counts[key],'href':ROOT_URL+key+'/'} for key,value in SECTIONS.items()],
        'database_home_url':'/soulslike/elden-ring-vins/','database_base_url':ROOT_URL,
        'database_category_prefix':ROOT_URL+'?category=', 'database_builder_url':'/soulslike/elden-ring-vins/builder/',
        'database_game_options':options,'database_snapshot_ready':True,'database_uses_regulation':False,
        'database_build_token':'','regulation_version':'1.9.1','database_version_label':'Game version',
        'database_summary':'Weapons, armor, talismans, skills and boss combat evidence from the Vins game release.',
        'database_patch_history':(), 'database_activity_game_names':['Elden Ring Vins']})
    response['Cache-Control']='private, no-store'
    return response


def detail(request,category,row):
    source=record(row['stable_id'])
    item={**source,**row,'description':row['description'],'caption':source.get('lore_description') or '',
          'image_url':row.get('icon_url') or '', 'kind':CATEGORIES[category],
          'related_url':'/soulslike/elden-ring-vins/builder/?'+urlencode({'rh1' if category=='weapons' else 'boss':row['stable_id']}),
          'related_label':'Use in build' if category=='weapons' else 'Open Vins planner'}
    acquisition_labels={'enemy_lot':'Enemy drop','map_lot':'Treasure pickup','shop':'Shop inventory'}
    acquisitions=[{'source_label':acquisition_labels.get(value.get('source_type'),'Acquisition reference'),
                   'label':acquisition_labels.get(value.get('source_type'),'Acquisition reference'),
                   'description':'Quantity '+str(value.get('quantity',1)),'placements':[]}
                  for value in source.get('acquisitions') or []]
    item['weapon_acquisition_rows']=acquisitions;item['armor_acquisition_rows']=acquisitions
    item['talisman_acquisition_rows']=acquisitions
    if category=='armor':
        item.update(defense=(source.get('calculated') or {}).get('damage_negation_percent') or {},
                    resistances=(source.get('calculated') or {}).get('resistances') or {})
    if category=='bosses':
        from .boss_contracts import phases_for
        item['base_combat_phases']=phases_for(row['stable_id'])
    if category not in {'weapons','bosses'}:
        item.pop('related_url',None)
    response=render(request,'questlog_web/er_err_catalog_detail.html',{
        'web_user':request.web_user,'active_page':'soulslike_database','database_game':'erv',
        'database_game_label':'Elden Ring Vins','database_slug':'elden-ring-vins',
        'entity_type':category,'entity_label':CATEGORIES[category],'item':item})
    response['Cache-Control']='private, no-store'
    return response


@require_GET
def catalog_api(request,category):
    if category not in CATEGORIES:raise Http404('Unknown Vins category')
    key='aow' if category=='ashes' else category
    response=JsonResponse({'game':'erv','version':'1.9.1',key:catalog_rows(category)})
    response['Cache-Control']='private, no-store';response['X-Content-Type-Options']='nosniff'
    return response
