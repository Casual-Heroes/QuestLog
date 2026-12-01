"""Source-derived Vins weapon math; excludes combat/buff/proc assumptions."""
import math
import re
from functools import lru_cache
from .supplements import bank_row, bank_rows, read_document, supplement

STATS = {'strength': ('Strength', 'Strength'), 'dexterity': ('Agility', 'Dexterity'),
         'intelligence': ('Magic', 'Magic'), 'faith': ('Faith', 'Faith'), 'arcane': ('Luck', 'Luck')}
ELEMENTS = {'physical': ('Physics', 'physicsAtkRate'), 'magic': ('Magic', 'magicAtkRate'),
            'fire': ('Fire', 'fireAtkRate'), 'lightning': ('Thunder', 'thunderAtkRate'),
            'holy': ('Dark', 'darkAtkRate')}
STATUS_FIELDS={'poison':'poizonAttackPower','scarlet_rot':'diseaseAttackPower','bleed':'bloodAttackPower',
               'frost':'freezeAttackPower','sleep':'sleepAttackPower','madness':'madnessAttackPower','death_blight':'curseAttackPower'}
STARTING_WEAPON_FIELDS={'rh1':('equip_Wep_Right','wepParamType_Right1'),
    'rh2':('equip_Subwep_Right','wepParamType_Right2'),'rh3':('equip_Subwep_Right3','wepParamType_Right3'),
    'lh1':('equip_Wep_Left','wepParamType_Left1'),'lh2':('equip_Subwep_Left','wepParamType_Left2'),
    'lh3':('equip_Subwep_Left3','wepParamType_Left3')}


@lru_cache(maxsize=1)
def weapon_relationships():
    result={row['weapon_id']: row for row in read_document('calculator', 'relationships')['weapons']}
    from .param_decode import class_rows,decoded_row
    reinforcement_ids={row['id'] for row in bank_rows('ReinforceParamWeapon')}
    for menu in class_rows():
        if menu['join_status']!='resolved':continue
        fields=decoded_row('CharaInitParam',menu['chr_init_id'])['fields']
        for key,kind in STARTING_WEAPON_FIELDS.values():
            identity=fields.get(key)
            if type(identity) is not int or identity<0:continue
            if fields.get(kind)==1:
                custom=decoded_row('EquipParamCustomWeapon',identity)
                if custom is None:continue
                identity=custom['fields']['baseWepId']
            elif fields.get(kind)!=0:continue
            try:row=bank_row('EquipParamWeapon',identity)
            except ValueError:continue
            base=row['fields'].get('originEquipWep',identity)
            if base in result:continue
            try:row=bank_row('EquipParamWeapon',base)
            except ValueError:continue
            f=row['fields'];reinforce=f['reinforceTypeId']
            label=re.sub(r'^(?:\d+\s+)+','',row.get('name') or '').strip()
            if not label:continue
            result[base]={'weapon_id':base,'stable_id':'erv:weapon:'+str(base),'name':label,
                'reinforce_type_id':reinforce,'reinforce_row_ids':[reinforce+i for i in range(26) if reinforce+i in reinforcement_ids],
                'attack_element_correct_id':f['attackElementCorrectId'],
                'calc_correct_graph_ids':{name:f['correctType_'+suffix] for name,(suffix,_) in ELEMENTS.items()},
                'source_scope':'explicit_starting_class_equipment','name_status':'raw_regulation_label'}
    return result


@lru_cache(maxsize=1)
def weapon_variants():
    """Join actual supplied variants by origin row, not ER/ERR affinity offsets."""
    canonical=weapon_relationships();result={key:{} for key in canonical}
    reinforcement_ids={row['id'] for row in bank_rows('ReinforceParamWeapon')}
    for row in bank_rows('EquipParamWeapon'):
        fields=row['fields'];identity=row['id']
        origin=identity if identity in canonical else fields.get('originEquipWep')
        if origin not in canonical:continue
        label=re.sub(r'^(?:\d+\s+)+','',row.get('name') or '').strip()
        if label.startswith('[NPC]'):continue
        base=canonical[origin]['name']
        if identity==origin:affinity='Standard'
        elif label.endswith(base) and label[:-len(base)].strip():affinity=label[:-len(base)].strip()
        else:continue  # An ID offset is not enough evidence to name an affinity.
        if affinity in result[origin]:raise ValueError('Ambiguous Vins affinity identity')
        reinforce_id=fields['reinforceTypeId']
        # Reinforcement rows themselves prove the supported upgrade range.
        upgrades=[i for i in range(26) if reinforce_id+i in reinforcement_ids]
        if not upgrades:raise ValueError('Missing Vins reinforcement rows')
        maximum=max(upgrades)
        result[origin][affinity]={'affinity':affinity,'weapon_id':identity,'reinforce_type_id':reinforce_id,
            'attack_element_correct_id':fields['attackElementCorrectId'],
            'maximum_upgrade':maximum,'upgrades':upgrades,'calc_correct_graph_ids':{
                name:fields['correctType_'+suffix] for name,(suffix,_) in ELEMENTS.items()}}
    return result


def status_profile(weapon,reinforcement,stats):
    """Weapon contact buildup, not proc counts or a guessed attack sequence."""
    totals={};base_totals={};evidence=[]
    fields={'poison':'Poison','bleed':'Blood','sleep':'Sleep','madness':'Madness'}
    for index in range(3):
        base=weapon.get('spEffectBehaviorId'+str(index),-1)
        if type(base) is not int or base<0:continue
        effect_id=base+int(reinforcement.get('spEffectId'+str(index+1),0))
        effect=bank_row('SpEffectParam',effect_id)['fields']
        evidence.append({'table':'SpEffectParam','row_id':effect_id})
        for status,field in STATUS_FIELDS.items():
            amount=effect.get(field,0)
            if not amount:continue
            base_totals[status]=base_totals.get(status,0)+float(amount)
            multiplier=1
            if status in fields and effect.get('isUseStatusAilmentAtkPowerCorrect'):
                graph_id=weapon.get('correctType_'+fields[status])
                if type(graph_id) is not int:raise ValueError('Missing status scaling graph')
                graph=bank_row('CalcCorrectGraph',graph_id)['fields']
                multiplier+=float(weapon.get('correctLuck',0))*float(reinforcement.get('correctLuckRate',1))*graph_value(graph,stats['arcane'])/10000
                evidence.append({'table':'CalcCorrectGraph','row_id':graph_id})
            totals[status]=totals.get(status,0)+float(amount)*multiplier
    return {'base_status_buildup':base_totals,'status_buildup':{k:math.floor(v) for k,v in totals.items()},
        'status_evidence':evidence,'status_calculation_available':True,
        'status_scope':'Weapon buildup before attack-specific contact multipliers, buffs, target resistance and decay.',
        'hits_to_proc':None,'proc_prediction_requires_target':True}


def graph_value(fields, attribute):
    points = [float(fields[f'stageMaxVal{i}']) for i in range(5)]
    values = [float(fields[f'stageMaxGrowVal{i}']) for i in range(5)]
    if attribute <= points[0]:
        return values[0]
    for index in range(4):
        if attribute <= points[index + 1]:
            if points[index + 1] <= points[index]:
                raise ValueError('Invalid Vins scaling graph')
            t = (attribute - points[index]) / (points[index + 1] - points[index])
            adjustment = float(fields[f'adjPt_maxGrowVal{index}'])
            proportion = t ** adjustment if adjustment > 0 else 1 - (1 - t) ** (-adjustment) if adjustment < 0 else t
            return values[index] + (values[index + 1] - values[index]) * proportion
    return values[-1]


def analyze_weapon(weapon_id, upgrade_level, stats, affinity='Standard'):
    if type(weapon_id) is not int or type(upgrade_level) is not int:
        raise ValueError('Weapon and upgrade must be integers')
    if not isinstance(stats, dict) or set(stats) - set(STATS):
        raise ValueError('Unknown damage attribute')
    stats = {key: stats.get(key, 10) for key in STATS}
    if any(type(value) is not int or not 1 <= value <= 99 for value in stats.values()):
        raise ValueError('Attributes must be integers from 1 to 99')
    canonical = weapon_relationships().get(weapon_id)
    if canonical is None:
        raise ValueError('Unknown canonical Vins weapon')
    if not isinstance(affinity,str) or len(affinity)>80:raise ValueError('Invalid affinity')
    relationship = weapon_variants()[weapon_id].get(affinity)
    if relationship is None:raise ValueError('Unsupported affinity for this Vins weapon')
    reinforcement_id = relationship['reinforce_type_id'] + upgrade_level
    maximum=relationship['maximum_upgrade']
    if upgrade_level not in relationship['upgrades']:
        raise ValueError('Unsupported reinforcement level for this weapon')
    selected_weapon_id=relationship['weapon_id']
    weapon = bank_row('EquipParamWeapon', selected_weapon_id)['fields']
    reinforcement = bank_row('ReinforceParamWeapon', reinforcement_id)['fields']
    element_rules = bank_row('AttackElementCorrectParam', relationship['attack_element_correct_id'])['fields']
    elements = {}
    casting_terms = []
    for element, (suffix, rate_field) in ELEMENTS.items():
        base = float(weapon['attackBase' + suffix])
        rate = float(reinforcement[rate_field])
        upgraded_base = base * rate
        graph_id = relationship['calc_correct_graph_ids'][element]
        graph = bank_row('CalcCorrectGraph', graph_id)['fields']
        terms = []
        for stat, (correct_suffix, rule_suffix) in STATS.items():
            if not element_rules[f'is{rule_suffix}Correct_by{suffix}']:
                continue
            # The supplied fixtures cover ordinary channel scaling. Reject
            # overrides rather than silently treating their semantics as default.
            if element_rules[f'overwrite{rule_suffix}CorrectRate_by{suffix}'] != -1 or element_rules[f'Influence{rule_suffix}CorrectRate_by{suffix}'] != 100:
                raise ValueError('Channel-specific scaling override needs validation')
            correct = float(weapon['correct' + correct_suffix])
            correct_rate = float(reinforcement['correct' + correct_suffix + 'Rate'])
            value = graph_value(graph, stats[stat])
            multiplier = correct * correct_rate * value / 10000
            terms.append({'stat': stat, 'stat_value': stats[stat], 'weapon_correct': correct,
                          'reinforce_correct_rate': correct_rate, 'graph_id': graph_id,
                          'graph_value': value, 'multiplier': multiplier,
                          'scaled_attack': upgraded_base * multiplier})
            if element == 'magic' and (weapon.get('enableMagic') or weapon.get('enableMiracle')):
                casting_terms.append({'stat': stat, 'correct': correct, 'reinforce_correct_rate': correct_rate,
                                      'graph_value': value, 'bonus': correct * correct_rate * value / 100})
        scaling = sum(term['scaled_attack'] for term in terms)
        elements[element] = {'base_param': base, 'reinforce_rate': rate, 'upgraded_base': upgraded_base,
                             'scaling_terms': terms, 'scaled_attack': scaling,
                             'displayed_attack': math.floor(upgraded_base + scaling)}
    casting = math.floor(100 + sum(term['bonus'] for term in casting_terms)) if (weapon.get('enableMagic') or weapon.get('enableMiracle')) else None
    requirements = {stat: int(weapon['proper' + suffix]) for stat, suffix in (
        ('strength', 'Strength'), ('dexterity', 'Agility'), ('intelligence', 'Magic'), ('faith', 'Faith'), ('arcane', 'Luck'))}
    from .localization import item_text
    localized=item_text('weapons',weapon_id)
    return {'schema': 'questlog.erv-weapon-analysis.v1', 'game': 'erv', 'version': '1.9.1',
            'calculator_version': 'erv-source-sheet-v1', 'release_sha256': supplement('calculator')[1]['archive_sha256'],
            'weapon_id': weapon_id,'variant_weapon_id':selected_weapon_id,'affinity':affinity,
            'available_affinities':list(weapon_variants()[weapon_id]), 'stable_id': canonical['stable_id'],
            'name': localized['localized_name'] if localized else canonical['name'],
            'upgrade_level': upgrade_level, 'stats': stats, 'requirements': requirements,
            'attribute_coefficients':{key:float(weapon['correct'+suffix])/100 for key,(suffix,_) in STATS.items()},
            'upgraded_attribute_coefficients':{key:float(weapon['correct'+suffix])*float(reinforcement['correct'+suffix+'Rate'])/100 for key,(suffix,_) in STATS.items()},
            'requirements_met': all(stats[key] >= value for key, value in requirements.items()),
            'elements': elements, 'total_sheet_ar': sum(value['displayed_attack'] for value in elements.values()),
            'casting_scaling': casting, 'casting_terms': casting_terms,
            'sorcery_scaling': casting if weapon.get('enableMagic') else None,
            'incantation_scaling': casting if weapon.get('enableMiracle') else None,
            **status_profile(weapon,reinforcement,stats),
            'source_rows': {'EquipParamWeapon': selected_weapon_id, 'ReinforceParamWeapon': reinforcement_id,
                            'AttackElementCorrectParam': relationship['attack_element_correct_id']},
            'assumptions': ['One-handed reference attributes; no requirement penalties calculated.',
                            'Sheet attack and catalyst scaling are not damage per hit/cast.',
                            'No buffs, resident/conditional effects, status procs, target defenses or attack motion values applied.']}


@lru_cache(maxsize=1)
def validate_fixtures():
    fixtures = read_document('calculator', 'expected_calculations')['fixtures']
    if len(fixtures) < 8:
        raise ValueError('Incomplete calculator fixtures')
    for fixture in fixtures:
        result = analyze_weapon(fixture['weapon_id'], fixture['upgrade_level'], fixture['stats'])
        expected = fixture['expected']
        for key in ('total_sheet_ar', 'casting_scaling'):
            if result[key] != expected[key]:
                raise ValueError('Vins calculation fixture mismatch: ' + fixture['fixture_id'])
        for element in ELEMENTS:
            actual, wanted = result['elements'][element], expected['elements'][element]
            for key in ('base_param', 'reinforce_rate', 'upgraded_base', 'scaled_attack', 'displayed_attack'):
                if not math.isclose(actual[key], wanted[key], rel_tol=1e-10, abs_tol=1e-9):
                    raise ValueError('Vins elemental fixture mismatch: ' + fixture['fixture_id'])
    return {'fixtures_passed': len(fixtures), 'game': 'erv', 'version': '1.9.1'}
