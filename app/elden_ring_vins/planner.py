"""Vins-only equipment workspace. GET calculations never save player records."""
from django.shortcuts import render
from django.http import JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET
from app.questlog_web.helpers import add_web_user_context
from .release import records, record
from .calculator import STATS, analyze_weapon, weapon_relationships, validate_fixtures

ATTRIBUTES = ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')
WEAPON_SLOTS = ('rh1','rh2','rh3','lh1','lh2','lh3')
ARMOR_SLOTS = {'helm':'head','chest':'body','gauntlets':'arms','legs':'legs'}


def build_context(request):
    stats = {}; errors = []
    classes=records('classes')
    class_id=request.GET.get('class','')
    selected_class=next((row for row in classes if row['stable_id']==class_id),None)
    if class_id and selected_class is None:errors.append('Invalid Vins starting class.')
    if selected_class and (type(selected_class.get('level')) is not int or
            any(type(selected_class.get(key)) is not int or not 1<=selected_class[key]<=99 for key in ATTRIBUTES)):
        errors.append('Vins starting class level or base attributes are unresolved.')
        selected_class=None
    for name in ATTRIBUTES:
        try:
            value = int(request.GET.get(name,selected_class[name] if selected_class else 10))
            if not 1 <= value <= 99: raise ValueError
        except (ValueError,TypeError):
            value = 10; errors.append('Invalid '+name+' value; enter an integer from 1 to 99.')
        stats[name] = value
        if selected_class and value < selected_class[name]:
            errors.append(name.title()+' cannot be below the selected class base attribute.')
    valid_stats = not errors
    level=(selected_class['level']+sum(stats[key]-selected_class[key] for key in ATTRIBUTES)
           if selected_class and valid_stats else None)
    weapon_choices = records('weapons')
    weapon_index = {row['stable_id']:row for row in weapon_choices}
    equipment = {row['stable_id']:row for category in ('armor','talismans') for row in records(category)}
    weapon_slots = []; analyses = []; selected_equipment = []
    for slot in WEAPON_SLOTS:
        identity = request.GET.get(slot,'')
        choice = weapon_index.get(identity)
        if identity and choice is None:errors.append('Invalid Vins weapon in '+slot.upper()+'.')
        try: upgrade = int(request.GET.get(slot+'_upgrade','0'))
        except (ValueError,TypeError): upgrade = -1
        weapon_slots.append({'key':slot,'name':slot.upper(),'selected':identity,'upgrade':upgrade})
        if choice:
            selected_equipment.append(choice)
            if not valid_stats:continue
            try:
                validate_fixtures()
                result = analyze_weapon(int(identity.rsplit(':',1)[1]),upgrade,{key:stats[key] for key in STATS},
                                        affinity=request.GET.get(slot+'_affinity','Standard'))
                result.update(slot=slot.upper(),database_url=choice['detail_url'],
                    channels=[{'name':key.title(),'value':value['displayed_attack']} for key,value in result['elements'].items()])
                analyses.append(result)
            except (ValueError,TypeError,KeyError,OSError):errors.append('Cannot calculate '+choice['name']+' at that upgrade.')
    armor_choices = []; negation_remaining = {}; armor_poise = 0
    for slot, source_slot in ARMOR_SLOTS.items():
        choices = []
        for row in records('armor'):
            data = armor_data(row['stable_id'])
            if str(data.get('slot','')).casefold() in {source_slot,slot}:
                choices.append(row)
        identity=request.GET.get(slot,''); selected=equipment.get(identity)
        if identity and (selected is None or identity not in {row['stable_id'] for row in choices}):
            errors.append('Invalid armor slot selection.');selected=None
        armor_choices.append({'key':slot,'name':slot.title(),'choices':choices,'selected':identity})
        if selected:
            selected_equipment.append(selected);data=armor_data(identity)
            armor_poise+=float(data.get('poise') or 0)
            for channel,value in ((data.get('calculated') or {}).get('damage_negation_percent') or {}).items():
                negation_remaining[channel]=negation_remaining.get(channel,1)*(1-float(value)/100)
    talismans = []
    for index in range(1,5):
        slot='talisman'+str(index);identity=request.GET.get(slot,'')
        selected=equipment.get(identity)
        if identity and (not selected or selected['type']!='talismans'):
            errors.append('Invalid Vins talisman.');selected=None
        talismans.append({'key':slot,'name':'Talisman '+str(index),'selected':identity})
        if selected:selected_equipment.append(selected)
    talisman_ids=[row['selected'] for row in talismans if row['selected']]
    if len(talisman_ids)!=len(set(talisman_ids)):
        errors.append('The same talisman cannot occupy more than one slot.')
    unknown_weights=[row['name'] for row in selected_equipment if row.get('weight') is None]
    total_weight=sum(float(row['weight']) for row in selected_equipment if row.get('weight') is not None)
    selected_boss=next((row for row in records('bosses') if row['stable_id']==request.GET.get('boss')),None)
    boss_phases=[];boss_evidence=None
    if selected_boss:
        try:
            from .boss_contracts import encounter_evidence
            boss_evidence=encounter_evidence(selected_boss['stable_id']);boss_phases=boss_evidence['phases']
        except (OSError,ValueError,KeyError):errors.append('Boss phase evidence is unavailable.')
    elif request.GET.get('boss'):errors.append('Invalid Vins boss target.')
    context={'web_user':request.web_user,'active_page':'soulslike_erv',
        'attributes':[{'key':key,'name':key.title(),'value':value} for key,value in stats.items()],
        'weapon_choices':weapon_choices,'weapon_slots':weapon_slots,'analyses':analyses,
        'armor_slots':armor_choices,'talismans':talismans,'talisman_choices':records('talismans'),
        'selected_equipment':selected_equipment,'total_weight':round(total_weight,2),
        'unknown_weights':unknown_weights,'armor_poise':armor_poise,
        'armor_negation':[{'name':key.title(),'value':round((1-value)*100,2)} for key,value in negation_remaining.items()],
        'class_choices':classes,'selected_class':selected_class,'level':level,
        'boss_choices':records('bosses'),'selected_boss':selected_boss,'boss_phases':boss_phases,
        'boss_evidence':boss_evidence,'errors':errors}
    return context


@require_GET
@ensure_csrf_cookie
@add_web_user_context
def builder(request):
    context=build_context(request)
    upgrades={slot['key']:max(0,min(slot['upgrade'],25)) for slot in context['weapon_slots']}
    context.update(vins_builder_mode=True,builder_game='erv',canonical_builder_url='/soulslike/builder/',
        stats_list=[(key,key.title(),'teal') for key in ATTRIBUTES],
        derived_stats=[('hp','HP'),('fp','FP'),('stam','Stamina'),('eqload','Equip Load'),('poise','Poise'),('weight','Weight'),('roll','Roll Type')],
        weapon_slots=[(key,('Right Hand ' if key.startswith('rh') else 'Left Hand ')+key[-1],
                       'fas fa-sword' if key.startswith('rh') else 'fas fa-shield-alt',
                       'right' if key.startswith('rh') else 'left') for key in WEAPON_SLOTS],
        armor_selection_slots=context['armor_slots'],
        armor_slots=[('helm','Helm','fas fa-hard-hat'),('chest','Chest','fas fa-shirt'),
                     ('gauntlet','Gauntlets','fas fa-mitten'),('leg','Legs','fas fa-walking')],
        talisman_slots=[1,2,3,4],playstyle_tags=[('pve','PvE')],
        vins_seed={'game':'erv','stats':{row['key']:row['value'] for row in context['attributes']},
            'class':context['selected_class']['stable_id'] if context['selected_class'] else '',
            'level':context['level'],
            'slots':{key:str(request.GET.get(key,'') or '')[:160] for key in (*WEAPON_SLOTS,*ARMOR_SLOTS,'talisman1','talisman2','talisman3','talisman4')},
            'upgrades':upgrades,
            'affinities':{key:str(request.GET.get(key+'_affinity','Standard'))[:80] for key in WEAPON_SLOTS},
            'boss':str(request.GET.get('boss','') or '')[:160],'name':''})
    response=render(request,'questlog_web/vins_builder.html',context)
    response['Cache-Control']='private, no-store'
    return response


@require_GET
def build_analysis(request):
    allowed={*ATTRIBUTES,*WEAPON_SLOTS,*ARMOR_SLOTS,'talisman1','talisman2','talisman3','talisman4','boss','class',
             *(slot+'_upgrade' for slot in WEAPON_SLOTS),*(slot+'_affinity' for slot in WEAPON_SLOTS)}
    if set(request.GET)-allowed or len(request.META.get('QUERY_STRING',''))>8192:
        return JsonResponse({'error':'Invalid Vins calculation inputs'},status=400)
    request.web_user=getattr(request,'web_user',None)
    context=build_context(request)
    response=JsonResponse({key:context[key] for key in ('analyses','level','total_weight','unknown_weights','armor_poise','armor_negation','boss_phases','boss_evidence','errors')})
    response['Cache-Control']='private, no-store'
    return response


from functools import lru_cache

@lru_cache(maxsize=1024)
def armor_data(identity):
    source=record(identity)
    # Cache only equipment facts, never the large acquisition/location graph.
    return {key:source.get(key) for key in ('slot','poise','calculated')}
