"""Vins base encounter facts adapted to the actual shared ER/ERR boss page."""
import re
from urllib.parse import urlencode
from .encounters import encounter_evidence


def damage_presentation(negations):
    rows=[]
    for entry in negations:
        label=entry['name'];value=float(entry['value']);multiplier=1-value/100
        response=(f'{abs(value):g}% weakness' if value<0 else f'{value:g}% absorbed' if value>0 else 'Neutral')
        rows.append({'label':label,'negation':value,'multiplier':multiplier,
            'multiplier_label':f'{multiplier:.2f}×','gets_through':100-value,
            'response_label':response,'rating':response,
            'response_detail':f'{abs(value):g}% bonus damage' if value<0 else f'{value:g}% damage reduction' if value>0 else 'No damage increase or reduction',
            'rating_key':'best' if value<0 else 'strong' if value==0 else 'reduced'})
    rows.sort(key=lambda r:(r['negation'],r['label']))
    maximum=max([100]+[r['gets_through'] for r in rows])
    for entry in rows:
        entry.update(meter_value=max(0,entry['gets_through']),meter_max=maximum,
                     gap_from_best=entry['negation']-rows[0]['negation'])
    best=rows[0] if rows else {};worst=rows[-1] if rows else {}
    best_rows=[r for r in rows if r['negation']==best['negation']]
    worst_rows=[r for r in rows if r['negation']==worst['negation']]
    return {'damage_rows':rows,'best_damage_label':' / '.join(r['label'] for r in best_rows),
        'best_damage_heading':'Weak to' if best.get('negation',0)<0 else 'Least resisted',
        'best_damage_summary':best.get('response_detail','Not confirmed'),
        'best_damage_multiplier_label':best.get('multiplier_label','Not confirmed'),
        'best_damage_tied':len(best_rows)>1,'worst_damage_label':' / '.join(r['label'] for r in worst_rows),
        'worst_damage_tied':len(worst_rows)>1,'worst_damage_row':worst}


def context(request,source,row):
    from .catalog import ROOT_URL
    from app.questlog_web.soulslike_database_release import _SOULSLIKE_DATABASE_GAME_OPTIONS
    evidence=encounter_evidence(source['stable_id']);profiles=evidence['phases']
    default=next((i for i,p in enumerate(profiles,1) if p.get('primary_for_record')),1)
    raw=request.GET.get('part',str(default))
    if not re.fullmatch('[0-9]{1,3}',raw) or not 1<=int(raw)<=len(profiles):
        raise ValueError('Choose a listed boss or form.')
    selected=int(raw);profile=profiles[selected-1]
    classifications=set(source.get('phase_classifications') or [])
    components='encounter_components' in classifications
    sequential='true_sequential_phases' in classifications and not components
    choices=[{'key':str(i),'name':p['name'],
        'label':('Phase '+str(p['ordinal'])+' · ' if sequential else '')+p['name'],
        'selected':i==selected} for i,p in enumerate(profiles,1)]
    negations=profile.get('negation') or [];status=profile.get('status_resistance') or {}
    stance=profile.get('stance')
    boss={'name':row['name'],'hp':profile.get('hp'),'stance':stance,
        'area_scaling':{},'phase_presentation':'encounter_components' if components else '',
        'encounter_components':[{'name':p['name']} for p in profiles] if components else [],
        'profile_type':'vins_base_character'}
    options=list(_SOULSLIKE_DATABASE_GAME_OPTIONS)
    if not any(r['key']=='erv' for r in options):options.insert(2,{'key':'erv','label':'Elden Ring Vins'})
    return {'web_user':request.web_user,'active_page':'soulslike_database',
        'database_game':'erv','database_game_label':'Elden Ring Vins','database_game_options':options,
        'database_base_url':ROOT_URL,'database_build_token':'','regulation_version':'1.9.1',
        'boss_key':source['stable_id'],'boss':boss,'combat_profile_complete':False,
        'damage_negation_verified':bool(negations),'status_resistance_verified':bool(status),
        'status_rows':[{'key':key,'label':key.replace('_',' ').title(),'immune':False,
            'threshold':value,'threshold_display':f'{value:g}','later_procs':[]}
            for key,value in status.items()],
        'vins_profiles':choices,'vins_selected_profile':profile['name'],
        'vins_profile_label':'Combatant' if components else 'Phase' if sequential else 'Boss / form',
        'vins_defenses':profile.get('defenses') or [],
        'vins_stance':stance if isinstance(stance,(int,float)) and 0<=stance<999 else None,
        'vins_components':components,'vins_unresolved':bool(evidence.get('unresolved')),
        'vins_planner_url':'/soulslike/elden-ring-vins/builder/?'+urlencode({'boss':source['stable_id']}),
        'warden_user_agents_available':False,'journey_cycle':{'cycle':0},
        **damage_presentation(negations)}
