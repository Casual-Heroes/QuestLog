"""Adapt isolated Vins calculations to the existing ER/ERR weapon-detail UI."""
import re
from urllib.parse import urlencode
from .calculator import STATS,analyze_weapon,weapon_variants
from .supplements import bank_row
from .acquisitions import acquisition_details

SHORT={'strength':'str','dexterity':'dex','intelligence':'int','faith':'fai','arcane':'arc'}


def context(request,source,row):
    from app.questlog_web.soulslike_database_release import _BOSS_WEAPON_TYPE_LABELS,_SOULSLIKE_DATABASE_GAME_OPTIONS
    identity=int(source['stable_id'].rsplit(':',1)[1]);variants=weapon_variants()[identity]
    stats={}
    for key in STATS:
        raw=request.GET.get(key,request.GET.get(SHORT[key],'10'))
        if not re.fullmatch('[0-9]{1,2}',raw) or not 1<=int(raw)<=99:
            raise ValueError('Enter attributes from 1 to 99.')
        stats[key]=int(raw)
    raw=request.GET.get('upgrade','0')
    if not re.fullmatch('[0-9]{1,2}',raw):raise ValueError('Choose a supported upgrade level.')
    upgrade=int(raw);levels=sorted({v for variant in variants.values() for v in variant['upgrades']})
    if upgrade not in levels:raise ValueError('Choose a supported upgrade level.')
    comparisons=[];unavailable=[]
    for affinity,variant in variants.items():
        if upgrade not in variant['upgrades']:
            unavailable.append(affinity+' does not support +'+str(upgrade)+'.');continue
        try:
            calculated=analyze_weapon(identity,upgrade,stats,affinity)
        except ValueError:
            unavailable.append(affinity+' cannot be calculated yet.');continue
        fields=bank_row('EquipParamWeapon',variant['weapon_id'])['fields']
        requirements={SHORT[key]:value for key,value in calculated['requirements'].items() if value>0}
        comparisons.append({
            'affinity':affinity,'affinity_label':affinity,'upgrade_level':upgrade,
            'max_upgrade':variant['maximum_upgrade'],'weight':fields.get('weight'),
            'ar':calculated['total_sheet_ar'],
            'ar_breakdown':{key.title():v['displayed_attack'] for key,v in calculated['elements'].items() if v['displayed_attack']},
            'attack_progression':[{'type':key.title(),'base':round(v['base_param'],2),
                'selected':round(v['upgraded_base'],2)} for key,v in calculated['elements'].items() if v['base_param']],
            'selected_scaling':{SHORT[key]:f'{value:.3g}×' for key,value in calculated['upgraded_attribute_coefficients'].items() if value},
            'requirements':requirements,'requirements_met':calculated['requirements_met'],
            'unmet':[SHORT[key] for key,value in calculated['requirements'].items() if stats[key]<value],
            'status_buildup':[{'label':key.replace('_',' ').title(),'value':round(value,2)} for key,value in calculated['status_buildup'].items()],
            'status_application':{},'sorcery_scaling':calculated['sorcery_scaling'],
            'incantation_scaling':calculated['incantation_scaling'],
            'analysis':calculated})
    comparisons.sort(key=lambda r:(-r['ar'],r['affinity']))
    fields=source.get('param') or {};skill=source.get('skill') or {}
    native_skill={'name':skill.get('name')}
    if skill.get('param',{}).get('useMagicPoint_L2',-1)>=0:
        native_skill['fp_cost']=skill['param']['useMagicPoint_L2']
    details=acquisition_details(source)
    from .catalog import ROOT_URL
    query={**stats,'rh1':source['stable_id'],'rh1_upgrade':upgrade}
    selected=request.GET.get('affinity')
    if selected in variants:query['rh1_affinity']=selected
    else:query['rh1_affinity']='Standard'
    options=list(_SOULSLIKE_DATABASE_GAME_OPTIONS)
    if not any(r['key']=='erv' for r in options):options.insert(2,{'key':'erv','label':'Elden Ring Vins'})
    return {'web_user':request.web_user,'active_page':'soulslike_database',
        'database_game':'erv','database_game_label':'Elden Ring Vins','database_game_options':options,
        'database_base_url':ROOT_URL,'database_build_token':'','regulation_version':'1.9.1',
        'weapon_name':row['name'],'weapon_icon_url':row.get('icon_url') or '',
        'weapon_description':source.get('effect_description') or '',
        'weapon_lore':source.get('lore_description') or source.get('caption') or '',
        'weapon_class':_BOSS_WEAPON_TYPE_LABELS.get(source.get('weapon_type'),'Weapon'),
        'weapon_native_skill':native_skill,
        'weapon_guard':{label:fields[key] for key,label in (
            ('physGuardCutRate','Physical guard'),('magGuardCutRate','Magic guard'),
            ('fireGuardCutRate','Fire guard'),('thunGuardCutRate','Lightning guard'),
            ('darkGuardCutRate','Holy guard'),('staminaGuardDef','Guard boost')) if key in fields},
        'weapon_is_fixed':len(variants)==1,'weapon_upgrade_levels':levels,
        'weapon_upgrade_level':upgrade,'weapon_max_upgrade':max(levels),
        'weapon_upgrade_material':'Vins upgrade path','calculator_stats':stats,
        'affinity_rows':comparisons,'weapon_calculation_warnings':unavailable,
        'weapon_acquisition':details['rows'],'vins_acquisition_details':details,
        'item':{'vins_acquisition_details':details},
        'weapon_builder_url':'/soulslike/elden-ring-vins/builder/?'+urlencode(query)}
