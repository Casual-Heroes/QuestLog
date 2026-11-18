"""Vins adapters for the existing ER/ERR database and equipment components."""
from collections import Counter
from functools import lru_cache
import json
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET
from urllib.parse import urlencode
from .release import CATEGORIES, records, record
from .calculator import analyze_weapon, weapon_relationships, weapon_variants

ROOT_URL='/soulslike/database/elden-ring-vins/'
SHORT={'strength':'str','dexterity':'dex','intelligence':'int','faith':'fai','arcane':'arc'}
SECTIONS={
 'classes':('Starting Classes','fa-user','Inspect real starting levels, attributes and equipment references.'),
 'weapons':('Weapons','fa-shield-halved','Compare weapon attacks, requirements, scaling and upgrade progress.'),
 'armor':('Armor','fa-shirt','Review defenses, resistance, poise and equipment weight.'),
 'talismans':('Talismans','fa-gem','Find equipment effects and prepare your loadout.'),
 'ashes':('Ashes of War','fa-wand-sparkles','Browse the supplied weapon skills and compatibility references.'),
 'spells':('Magic','fa-hat-wizard','Spell costs, slots, requirements and source evidence; not spell damage simulation.'),
 'affinities':('Affinities','fa-fire','Inspect Vins affinity and reinforcement evidence.'),
 'tears':('Crystal Tears','fa-flask','Source descriptions and effect references, without assumed calculated effects.'),
 'spirits':('Spirit Ashes','fa-ghost','Source descriptions, costs and summon references.'),
 'goods':('Items & Goods','fa-box-open','Consumables, materials and other supplied item records.'),
 'bosses':('Bosses','fa-skull','Explore encounters, phase profiles and base combat evidence.'),
 'npcs':('NPCs','fa-users','Find characters, dialogue and verified placements.'),
}


def evidence_rows(data):
    """Keep supplied evidence inspectable without interpreting unresolved fields."""
    return [{'name':str(key).replace('_',' ').title(),
             'value':json.dumps(value,ensure_ascii=False,indent=2) if isinstance(value,(dict,list))
                     else ('Unresolved' if value is None else str(value))}
            for key,value in data.items()]


def reference_links(data):
    """Publish only links explicitly supplied by the Vins projection."""
    result=[];seen=set()
    def visit(value):
        if isinstance(value,dict):
            for key in ('detail_url','original_detail_url'):
                url=value.get(key)
                if isinstance(url,str) and url.startswith(ROOT_URL) and url not in seen:
                    seen.add(url);result.append({'url':url,'name':value.get('name') or value.get('stable_id') or 'Source item',
                                                'slot':value.get('slot') or ''})
            for nested in value.values():visit(nested)
        elif isinstance(value,list):
            for nested in value:visit(nested)
    visit({key:value for key,value in data.items() if key!='detail_url'})
    return result


def class_overview(source):
    """Explicit player-facing class fields; internal record evidence stays in APIs."""
    attributes = [(key, label, short) for key, label, short in (
        ('vigor','Vigor','VIG'), ('mind','Mind','MND'), ('endurance','Endurance','END'),
        ('strength','Strength','STR'), ('dexterity','Dexterity','DEX'),
        ('intelligence','Intelligence','INT'), ('faith','Faith','FAI'), ('arcane','Arcane','ARC'))]
    slots = {
        **{'rh'+str(i): ('Weapons', 'Right hand '+str(i)) for i in range(1,4)},
        **{'lh'+str(i): ('Weapons', 'Left hand '+str(i)) for i in range(1,4)},
        'helm': ('Armor','Head'), 'chest': ('Armor','Chest'),
        'gauntlets': ('Armor','Hands'), 'legs': ('Armor','Legs'),
        **{'talisman'+str(i): ('Talismans','Talisman '+str(i)) for i in range(1,5)},
    }
    groups = {label: [] for label in ('Weapons','Armor','Talismans')}
    for entry in source.get('starting_equipment') or []:
        if entry.get('slot') not in slots:
            continue
        group, label = slots[entry['slot']]
        url = entry.get('detail_url')
        url = url if isinstance(url,str) and url.startswith(ROOT_URL) else None
        groups[group].append({**entry, 'slot_label': label, 'url': url,
                              'name': entry.get('name') or 'Starting item unavailable'})
    spell_ids = source.get('starting_spells') or []
    spells = {r['id']: r for r in records('spells')} if spell_ids else {}
    return {
        'attributes': [{'label': label, 'short': short, 'value': source.get(key)}
                       for key,label,short in attributes],
        'equipment_groups': [{'label': label, 'items': entries} for label,entries in groups.items() if entries],
        'spells': [{'name': spells[identity]['name'], 'url': spells[identity]['detail_url']}
                   if identity in spells else {'name': 'Starting spell unavailable', 'url': None}
                   for identity in spell_ids],
    }


@lru_cache(maxsize=16)
def catalog_rows(category):
    if category not in CATEGORIES:raise ValueError('Unknown Vins category')
    result=[]
    for source in records(category):
        data=source if category in {'classes','spells','affinities','tears','spirits'} else record(source['stable_id'])
        param=data.get('param') or {}
        row={**source,'id':data.get('id'),'image_url':source.get('icon_url') or '',
             'effect':source.get('description') or '', 'detail_url':source['detail_url'],
             'requirements':{SHORT.get(k,k):v for k,v in (source.get('requirements') or {}).items()},
             'location_summary':('Verified placements available' if source.get('location_count') else 'See acquisition details'),
             'regulation_verified':True}
        if category=='weapons':
            from app.questlog_web.soulslike_database_release import _BOSS_WEAPON_TYPE_LABELS
            identity=int(source['stable_id'].rsplit(':',1)[1]);relationship=weapon_relationships()[identity]
            maximum=max(relationship['reinforce_row_ids'])-relationship['reinforce_type_id']
            calc=analyze_weapon(identity,0,{})
            row.update(type=_BOSS_WEAPON_TYPE_LABELS.get(data.get('weapon_type'),'Weapon'),
                damage={key:calc['elements'][channel]['base_param'] for key,channel in (('phy','physical'),('mag','magic'),('fir','fire'),('lit','lightning'),('hol','holy'))},
                max_upgrade=maximum,is_somber=maximum==10,available_affinities=calc['available_affinities'],
                affinity_upgrades={name:value['upgrades'] for name,value in weapon_variants()[identity].items()},
                special=(data.get('skill') or {}).get('name') or '',critical=param.get('throwAtkRate'),
                scaling={SHORT[key]:str(round(value,4))+'×' for key,value in calc['attribute_coefficients'].items() if value},
                scaling_coefficients=calc['attribute_coefficients'],
                scaling_scope='Decoded base coefficients, not guessed letter grades.',
                native_status_verified=calc.get('status_calculation_available',False),
                innate_statuses=[{'status':key,'amount':value} for key,value in calc.get('base_status_buildup',{}).items()],
                native_statuses=calc.get('base_status_buildup',{}),status_buildup=calc.get('status_buildup',{}),reference_calculation=calc,
                upgrades=[value-relationship['reinforce_type_id'] for value in relationship['reinforce_row_ids']])
        elif category=='armor':
            computed=data.get('calculated') or {}
            row.update(type=data.get('slot') or 'Armor',poise=data.get('poise'),
                defense=computed.get('damage_negation_percent') or {},resistances=computed.get('resistances') or {})
        elif category=='bosses':
            from .boss_contracts import encounter_evidence
            evidence=encounter_evidence(source['stable_id']);phases=evidence['phases']
            sequential='true_sequential_phases' in (data.get('phase_classifications') or [])
            first=next((p for p in phases if p.get('primary_for_record')),phases[0] if phases else {})
            defenses={v['name'].lower():v['value'] for v in first.get('defenses',[])}
            negation={v['name'].lower():v['value'] for v in first.get('negation',[])}
            row.update(tier='boss',tier_label='Base phase profile',combat_verified=any(p.get('hp') is not None for p in phases),
                combat={'hp':first.get('hp'),'defense':defenses.get('physical'),
                        'stance':first.get('stance'),'stance_verified':first.get('stance') is not None,
                        'status_resistance':first.get('status_resistance') or {},
                        'damage_negation':negation,'phases':len(phases),
                        'phase_profiles':[{**phase,'label':('Phase '+str(phase.get('ordinal','?'))+' · ' if sequential else '')+phase.get('name',''),
                                           'damage_negation':{v['name'].lower():v['value'] for v in phase.get('negation',[])}}
                                          for phase in phases]},
                location='See encounter placements',region='',combat_profile_note='Before resident and event effects',
                boss_key=source['stable_id'],vins_base_phases=phases,
                encounter_evidence={**{key:evidence.get(key) for key in ('coverage','unresolved','base_archive_sha256')},
                                    'contract_ids':[value['encounter_id'] for value in evidence['contracts']]})
        elif category=='ashes':
            from .presentation import ash_profile
            profile=ash_profile(data)
            row.update(description=profile['description'],affinity='Weapon-dependent',
                fp_cost=profile['fp_cost'],fp_costs=profile['fp_costs'],fp_cost_status=profile['fp_cost_status'],
                compatibility_label=profile['compatibility_label'],aow_id=data.get('id'),skill_details=profile)
        elif category in {'classes','spells','affinities','tears','spirits'}:
            # These are display rows from knowledge, not vanilla ER fallbacks.
            row.update(data)
            row['detail_url']=source['detail_url']
            row['image_url']=data.get('image_url') or source.get('icon_url') or ''
            row['requirements']={SHORT.get(k,k):v for k,v in (data.get('requirements') or {}).items()}
            if category=='spells':row['type']=data.get('magic_type') or data.get('spell_type') or 'Magic'
            if category=='affinities':
                from .presentation import affinity_profile
                profile=affinity_profile(row['name'])
                row.update(damage_types=profile['damage_channels'],scaling_stats=profile['scaling_attributes'])
        if category in {'weapons','armor','talismans','ashes','goods','spells','spirits','tears'}:
            from .acquisitions import acquisition_summary
            row.update(acquisition_summary(data))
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
        'database_summary':'Classes, equipment, magic and encounter evidence from the Vins game release. Unresolved effects remain explicitly unresolved.',
        'database_patch_history':(), 'database_activity_game_names':['Elden Ring Vins']})
    response['Cache-Control']='private, no-store'
    return response


def detail(request,category,row):
    source=record(row['stable_id'])
    if category=='bosses':
        from .boss_detail import context
        from django.http import HttpResponseBadRequest
        try:values=context(request,source,row)
        except ValueError:
            response=HttpResponseBadRequest('Choose a listed boss or form.')
            response['Cache-Control']='private, no-store'
            return response
        response=render(request,'questlog_web/soulslike_boss_detail.html',values)
        response['Cache-Control']='private, no-store'
        return response
    if category=='weapons':
        from .weapon_detail import context
        from django.http import HttpResponseBadRequest
        try:values=context(request,source,row)
        except ValueError:
            response=HttpResponseBadRequest('Choose a supported upgrade level and attributes from 1 to 99.')
            response['Cache-Control']='private, no-store'
            return response
        response=render(request,'questlog_web/soulslike_weapon_detail.html',values)
        response['Cache-Control']='private, no-store'
        return response
    item={**source,**row,'description':source.get('description') or row.get('description') or '',
          'caption':source.get('lore_description') or source.get('caption') or '',
          'image_url':row.get('icon_url') or '', 'kind':CATEGORIES[category],
          'related_url':'/soulslike/elden-ring-vins/builder/?'+urlencode({'rh1' if category=='weapons' else 'boss':row['stable_id']}),
          'related_label':'Use in build' if category=='weapons' else 'Open Vins planner'}
    from .acquisitions import acquisition_details
    details=acquisition_details(source)
    item['vins_acquisition_details']=details
    acquisitions=[{**entry,'placements':[{
        'label':place.get('area_name') or 'Area name unavailable in the supplied export',
        'description':place.get('name') or '', 'url':None}
        for place in entry['placements']]} for entry in details['rows']]
    item['weapon_acquisition_rows']=acquisitions;item['armor_acquisition_rows']=acquisitions
    item['talisman_acquisition_rows']=acquisitions
    if category=='armor':
        item.update(defense=(source.get('calculated') or {}).get('damage_negation_percent') or {},
                    resistances=(source.get('calculated') or {}).get('resistances') or {})
    if category in {'spells','ashes','affinities','tears','spirits','goods'}:
        from .presentation import player_overview
        item['vins_player_overview']=player_overview(category,source)
        item['hide_map_panel']=True
    if category=='classes':
        item['class_overview']=class_overview(source)
        item.update(related_url='/soulslike/elden-ring-vins/builder/?'+urlencode({'class':row['stable_id']}),
                    related_label='Use starting class in planner')
    if category not in {'weapons','bosses','classes'}:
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
