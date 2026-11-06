"""Source-derived Vins weapon math; excludes combat/buff/proc assumptions."""
import math
from functools import lru_cache
from .supplements import bank_row, read_document, supplement

STATS = {'strength': ('Strength', 'Strength'), 'dexterity': ('Agility', 'Dexterity'),
         'intelligence': ('Magic', 'Magic'), 'faith': ('Faith', 'Faith'), 'arcane': ('Luck', 'Luck')}
ELEMENTS = {'physical': ('Physics', 'physicsAtkRate'), 'magic': ('Magic', 'magicAtkRate'),
            'fire': ('Fire', 'fireAtkRate'), 'lightning': ('Thunder', 'thunderAtkRate'),
            'holy': ('Dark', 'darkAtkRate')}


@lru_cache(maxsize=1)
def weapon_relationships():
    return {row['weapon_id']: row for row in read_document('calculator', 'relationships')['weapons']}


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


def analyze_weapon(weapon_id, upgrade_level, stats):
    if type(weapon_id) is not int or type(upgrade_level) is not int:
        raise ValueError('Weapon and upgrade must be integers')
    if not isinstance(stats, dict) or set(stats) - set(STATS):
        raise ValueError('Unknown damage attribute')
    stats = {key: stats.get(key, 10) for key in STATS}
    if any(type(value) is not int or not 1 <= value <= 99 for value in stats.values()):
        raise ValueError('Attributes must be integers from 1 to 99')
    relationship = weapon_relationships().get(weapon_id)
    if relationship is None:
        raise ValueError('Unknown canonical Vins weapon')
    reinforcement_id = relationship['reinforce_type_id'] + upgrade_level
    if upgrade_level < 0 or upgrade_level > 25 or reinforcement_id not in relationship['reinforce_row_ids']:
        raise ValueError('Unsupported reinforcement level for this weapon')
    weapon = bank_row('EquipParamWeapon', weapon_id)['fields']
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
    return {'schema': 'questlog.erv-weapon-analysis.v1', 'game': 'erv', 'version': '1.9.1',
            'calculator_version': 'erv-source-sheet-v1', 'release_sha256': supplement('calculator')[1]['archive_sha256'],
            'weapon_id': weapon_id, 'stable_id': relationship['stable_id'], 'name': relationship['name'],
            'upgrade_level': upgrade_level, 'stats': stats, 'requirements': requirements,
            'requirements_met': all(stats[key] >= value for key, value in requirements.items()),
            'elements': elements, 'total_sheet_ar': sum(value['displayed_attack'] for value in elements.values()),
            'casting_scaling': casting, 'casting_terms': casting_terms,
            'sorcery_scaling': casting if weapon.get('enableMagic') else None,
            'incantation_scaling': casting if weapon.get('enableMiracle') else None,
            'source_rows': {'EquipParamWeapon': weapon_id, 'ReinforceParamWeapon': reinforcement_id,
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
