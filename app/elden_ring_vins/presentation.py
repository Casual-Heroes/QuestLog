"""Allowlisted player views. Raw PARAM records are evidence, not page layouts."""
from functools import lru_cache
from .release import records
from .supplements import bank_row,bank_rows

MOUNT_LABELS={
    'Dagger':'Daggers','SwordNormal':'Straight swords','SwordLarge':'Greatswords',
    'SwordGigantic':'Colossal swords','SaberNormal':'Curved swords','SaberLarge':'Curved greatswords',
    'katana':'Katanas','SwordDoubleEdge':'Twinblades','SwordPierce':'Thrusting swords',
    'RapierHeavy':'Heavy thrusting swords','AxeNormal':'Axes','AxeLarge':'Greataxes',
    'HammerNormal':'Hammers','HammerLarge':'Great hammers','Flail':'Flails','SpearNormal':'Spears',
    'SpearLarge':'Great spears','SpearHeavy':'Heavy spears','SpearAxe':'Halberds','Sickle':'Reapers',
    'Knuckle':'Fists','Claw':'Claws','Whip':'Whips','AxhammerLarge':'Colossal weapons',
    'BowSmall':'Light bows','BowNormal':'Bows','BowLarge':'Greatbows','ClossBow':'Crossbows',
    'Ballista':'Ballistas','Staff':'Staves','Sorcery':'Sorcery catalysts','Talisman':'Sacred seals',
    'ShieldSmall':'Small shields','ShieldNormal':'Medium shields','ShieldLarge':'Greatshields','Torch':'Torches',
}


def ash_profile(source):
    from .skill_data import skills
    fields=source.get('param') or {};identity=fields.get('swordArtsParamId')
    skill=skills().get(identity);params=skill['fields'] if skill else {}
    costs=[{'label':label,'value':params['useMagicPoint_'+button],
            'input':label,'cost':params['useMagicPoint_'+button]}
           for button,label in (('L2','Skill input (L2)'),('R1','Light input (R1)'),
                                ('R2','Heavy input (R2)'),('L1','Left input (L1)'))
           if type(params.get('useMagicPoint_'+button)) is int and params['useMagicPoint_'+button]>=0]
    compatibility=[label for suffix,label in MOUNT_LABELS.items() if fields.get('canMountWep_'+suffix)==1]
    cost_status=('no_active_skill' if type(identity) is int and identity<0 else
        'unavailable' if skill is None else 'verified' if costs else 'no_configured_fp_input')
    return {'skill_id':identity,'skill_name':(skill.get('raw_name') if skill else None),
        'description':source.get('caption') or source.get('description') or '',
        'fp_cost':params.get('useMagicPoint_L2') if params.get('useMagicPoint_L2',-1)>=0 else None,
        'fp_costs':costs,'fp_cost_status':cost_status,'compatibility':compatibility,'compatibility_label':', '.join(compatibility[:3])+
            (f' +{len(compatibility)-3} more types' if len(compatibility)>3 else ''),
        'stamina_cost':None,'damage_calculated':False,
        'damage_note':'Damage depends on the equipped weapon, attributes and the attack that connects. A validated skill attack sequence is not available yet.',
        'source_rows':{'EquipParamGem':source.get('id'),'SwordArtsParam':identity} if skill else {'EquipParamGem':source.get('id')}}


@lru_cache(maxsize=1)
def affinity_profiles():
    from .calculator import weapon_variants
    profiles={};selected={}
    rows={int(r['stable_id'].rsplit(':',1)[1]):r for r in records('weapons')}
    for identity,variants in weapon_variants().items():
        if identity not in rows:continue
        for name,variant in variants.items():
            selected.setdefault(variant['weapon_id'],[]).append((identity,name,variant))
            profiles.setdefault(name,{'weapons':[],'channels':set(),'stats':set()})
    # One verified bank pass instead of thousands of per-variant SQLite opens.
    for source in bank_rows('EquipParamWeapon'):
        if source['id'] not in selected:continue
        fields=source['fields']
        damage=[label for field,label in (('attackBasePhysics','Physical'),('attackBaseMagic','Magic'),
            ('attackBaseFire','Fire'),('attackBaseThunder','Lightning'),('attackBaseDark','Holy')) if fields.get(field,0)>0]
        attributes=[label for field,label in (('correctStrength','Strength'),('correctAgility','Dexterity'),
            ('correctMagic','Intelligence'),('correctFaith','Faith'),('correctLuck','Arcane')) if fields.get(field,0)>0]
        for identity,name,variant in selected[source['id']]:
            profile=profiles[name];profile['channels'].update(damage);profile['stats'].update(attributes)
            profile['weapons'].append({'name':rows[identity]['name'],'url':rows[identity]['detail_url'],
                'damage_channels':damage,'scaling_attributes':attributes,'upgrades':variant['upgrades']})
    return {name:{'weapons':sorted(p['weapons'],key=lambda r:r['name'].casefold()),'weapon_count':len(p['weapons']),
        'damage_channels':sorted(p['channels']),'scaling_attributes':sorted(p['stats']),
        'note':'Damage channels and scaling can vary by weapon. Compare a specific weapon at your attributes and upgrade level; this is not a universal damage bonus.'}
        for name,p in profiles.items()}


def affinity_profile(name):
    return affinity_profiles().get(name,{'weapons':[],'weapon_count':0,'damage_channels':[],
        'scaling_attributes':[],'note':'No matching Vins affinity records.'})


def tear_effects(source):
    fields=source.get('param') or {}
    # The exported reference category must explicitly identify a SpEffect.
    if fields.get('refCategory')!=2 or type(fields.get('refId_default')) is not int:return {}
    try:row=bank_row('SpEffectParam',fields['refId_default'])
    except ValueError:return {}
    effects=[];f=row['fields']
    for field,label in (('maxHpRate','Maximum HP'),('maxMpRate','Maximum FP'),
        ('maxStaminaRate','Maximum stamina'),('equipWeightChangeRate','Equip-load limit')):
        value=f.get(field)
        if isinstance(value,(int,float)) and value!=1:
            effects.append({'label':label,'value':f'{(value-1)*100:+.2f}%'})
    return {'duration_seconds':f.get('effectEndurance') if f.get('effectEndurance',0)>0 else None,
        'effects':effects,'source_speffect_id':row['id'],
        'note':'Listed modifiers are individual decoded effects, not a simulation of every conditional interaction.'}


def player_overview(category,source):
    result={'description':source.get('caption') or source.get('lore_description') or source.get('description') or source.get('effect') or ''}
    if category=='spells':
        result.update(resources=[{'label':label,'value':source.get(field)} for field,label in (
            ('fp_cost','FP cost'),('stamina_cost','Stamina cost'),('slots','Memory slots'))],
            requirements=[{'label':label,'value':source.get('requirements',{}).get(field)} for field,label in (
                ('int','Intelligence'),('fai','Faith'),('arc','Arcane')) if source.get('requirements',{}).get(field,0)>0],
            spell_type=source.get('spell_type') or source.get('magic_type'),
            damage_note='Spell damage is not simulated. Casting scaling, spell attack values and the target must be combined before claiming damage per cast.')
    elif category=='ashes':result.update(ash_profile(source))
    elif category=='affinities':result.update(affinity_profile(source['name']))
    elif category=='tears':result.update(tear_effects(source))
    elif category=='spirits':
        result.update(resources=[{'label':label,'value':source.get(field)} for field,label in (('fp_cost','FP summon cost'),('hp_cost','HP summon cost'))
                                 if source.get(field) is not None])
    return result
