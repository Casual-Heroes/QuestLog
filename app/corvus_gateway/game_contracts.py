"""Discoverable calculation inputs: exact transport shape and native authority."""
from . import game_services as s

EXAMPLES={
    'elden_ring':{'vigor':40,'mind':15,'endurance':25,'strength':30,'dexterity':20,'intelligence':10,'faith':10,'arcane':10},
    'err':{'vigor':40,'mind':15,'endurance':25,'strength':30,'dexterity':20,'intelligence':10,'faith':10,'arcane':10},
    'erv':{'weapon_id':1000000,'upgrade_level':0,'stats':{'strength':20,'dexterity':20}},
    'crimson_desert':{},
    'mortal_shell_2':{'primary_weapon_id':'axatana','primary_weapon_level':20,'character_level':10},
    'nrftw':{},'remnant_2':{},'enshrouded':{},
    'dragons_dogma_2':{'vocation_id':'dd2:vocation:1','level':1},'ffxiv':{'count':3},
}
VALIDATORS={
    'elden_ring':'app.corvus_gateway.build_analysis.analyze_build',
    'err':'app.corvus_gateway.build_analysis.analyze_build',
    'erv':'app.elden_ring_vins.calculator.analyze_weapon',
    'crimson_desert':'app.crimson_desert.builds.read_snapshot',
    'mortal_shell_2':'app.mortal_shell_2.mortal_shell_2_builds.normalize_snapshot',
    'nrftw':'app.no_rest_for_the_wicked.views.api_nrftw_builder_calculate',
    'dragons_dogma_2':'app.dragons_dogma_2.views.api_dd2_build_stats',
    'remnant_2':'app.remnant_2.catalog.validate_build_state',
    'enshrouded':'app.enshrouded.builds.normalize_build_state',
    'ffxiv':'app.ffxiv.views_ffxiv._build_schedule',
}


def contract(game,operation):
    if operation not in s.CALCULATIONS[game]:s.fail('unsupported_calculation',422)
    from .game_deep import OPTION_FIELDS
    fields=set()
    if game in {'err','elden_ring'}:fields=OPTION_FIELDS.get({'boss-compare':'boss-matchup','audit-compare':'build-audit'}.get(operation,operation),set())
    elif game=='mortal_shell_2':fields={'boss_key','ng_plus'}
    elif game=='nrftw':fields={'target'}
    elif game=='dragons_dogma_2' and operation in {'boss-matchup','boss-compare'}:
        fields={'enemy_id','combat_mode','variant_id','lane','action_rate','damage_rate','damage_rate_action'}
    elif game=='remnant_2' and operation in {'snapshot','compare','boss-matchup','boss-compare'}:
        fields={'boss_id','scenario','status_count','difficulty','world_level','power_level','players'}
    option_properties={key:{} for key in sorted(fields)}
    for key in ('limit','offset','ng_plus','world_level','power_level','players','status_count'):
        if key in option_properties:option_properties[key]={'type':'integer','minimum':1 if key in {'limit','world_level','players'} else 0}
    if 'limit' in option_properties:option_properties['limit']['maximum']=50
    for key in ('affinity','objective','weapon_scope','innate_status','boss_key','boss_id','enemy_id'):
        if key in option_properties:option_properties[key]={'type':'string','maxLength':191 if key.endswith('_id') else 100}
    if 'wield_mode' in option_properties:option_properties['wield_mode']={'enum':['single','dual_wield']}
    if 'include_unusable' in option_properties:option_properties['include_unusable']={'type':'boolean'}
    if 'scenario' in option_properties:option_properties['scenario']={'enum':['static','triggered']}
    if 'weapons' in option_properties:option_properties['weapons']={'type':'array','minItems':1,'maxItems':4,'items':{
        'type':'object','additionalProperties':False,'required':['name'],'properties':{
            'name':{'type':'string'},'affinity':{'type':'string'},'upgrade_level':{'type':'integer','minimum':0,'maximum':25}}}}
    if game in {'err','elden_ring'} and 'objectives' in option_properties:
        from .comparisons import WEAPON_COMPARE_OBJECTIVES
        from .spell_analysis import SPELL_OBJECTIVES
        from .build_audit import BUILD_AUDIT_OBJECTIVES,BUILD_AUDIT_SECTIONS
        values=WEAPON_COMPARE_OBJECTIVES if operation=='weapon-compare' else SPELL_OBJECTIVES if operation=='spell-compare' else BUILD_AUDIT_OBJECTIVES
        option_properties['objectives']={'type':'array','minItems':1,'uniqueItems':True,'items':{'enum':sorted(values)}}
        if 'sections' in option_properties:option_properties['sections']={'type':'array','minItems':1,'uniqueItems':True,'items':{'enum':list(BUILD_AUDIT_SECTIONS)}}
    options={'type':'object','additionalProperties':False,'properties':option_properties}
    snapshot={'type':'object','description':'The native game state, validated by the website authority. No saved-resource, owner or credential selectors.'}
    if game in {'err','elden_ring'}:
        from .views import ANALYSIS_SNAPSHOT_FIELDS
        snapshot.update(additionalProperties=False,properties={key:{} for key in sorted(ANALYSIS_SNAPSHOT_FIELDS)})
    if game=='erv':
        snapshot.update(additionalProperties=False,required=['weapon_id'],properties={
            'weapon_id':{'type':'integer'},'upgrade_level':{'type':'integer','minimum':0,'maximum':25},
            'affinity':{'type':'string','maxLength':80,'default':'Standard'},'stats':{'type':'object'}})
    if game=='ffxiv':snapshot.update(additionalProperties=False,properties={'count':{'type':'integer','minimum':1,'maximum':20}})
    compare=operation in {'compare','boss-compare','audit-compare'}
    schema={'type':'object','additionalProperties':False,'required':['snapshots' if compare else 'snapshot'],
        'properties':{'options':options,'projection':{'type':'object','additionalProperties':False,
            'properties':{'field':{'type':'string','maxLength':300},'limit':{'type':'integer','minimum':1,'maximum':50},
                          'offset':{'type':'integer','minimum':0,'maximum':1000000}}}}}
    schema['properties']['snapshots' if compare else 'snapshot']=({'type':'array','minItems':2,
        'maxItems':2 if operation=='audit-compare' else 4,'items':snapshot} if compare else snapshot)
    return {'schema':'questlog.game-calculation-contract.v1','game':game,'operation':operation,
        'persistent':False,'request_schema':schema,'native_validator':VALIDATORS.get(game),
        'snapshot_example':EXAMPLES.get(game),
        'example_policy':'Shape/reference example only; select canonical catalog IDs and required matchup options.',
        'limits':{'maximum_request_bytes':s.MAX_BYTES,'maximum_response_bytes':s.MAX_RESPONSE_BYTES},
        'errors':{'400':'Invalid native selection or shape','403':'Scope or hub denied',
            '404':'No authorized record or exact catalog match','413':'Narrow requested data',
            '422':'Unsupported operation or absent source contract','429':'Rate/concurrency budget','503':'Unavailable source/engine'},
        'response_policy':'Native calculated metrics, assumptions, evidence and limitations remain authoritative; no universal winner.'}
