"""Read-only randomized spellblade plans, checked by their native planners."""
from math import prod
from random import Random
import re

from .protocol import Denied

GAMES = ('elden_ring', 'err', 'elden_ring_convergence')
ATTRIBUTES = ('vigor', 'mind', 'endurance', 'strength', 'dexterity', 'intelligence', 'faith', 'arcane')
ATTACK = {'str': 'strength', 'dex': 'dexterity', 'int': 'intelligence', 'fai': 'faith', 'arc': 'arcane'}
INPUT_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'properties': {'level': {'type': 'integer', 'minimum': 1, 'maximum': 713}},
}
STYLES = ('melee', 'caster', 'ranged', 'hybrid')
CONVERGENCE_SCHEMA = {**INPUT_SCHEMA, 'properties': {**INPUT_SCHEMA['properties'],
    'style': {'enum': [*STYLES, 'surprise']},
    'full': {'type': 'boolean'}, 'weapon': {'type': 'string', 'minLength': 1, 'maxLength': 120},
    'chaos': {'type': 'boolean'}}}
ARMOR_SETS = {
    'intelligence': (
        ('Carian Knight Helm', 'Carian Knight Armor', 'Carian Knight Gauntlets', 'Carian Knight Greaves'),
        ("Spellblade's Pointed Hat", "Spellblade's Traveling Attire", "Spellblade's Gloves", "Spellblade's Trousers"),
    ),
    'faith': (
        ('Confessor Hood', 'Confessor Armor', 'Confessor Gloves', 'Confessor Boots'),
        ('Blackflame Monk Hood', 'Blackflame Monk Armor', 'Blackflame Monk Gauntlets', 'Blackflame Monk Greaves'),
    ),
}
ARMOR_SLOTS = ('helm', 'chest', 'gauntlet', 'leg')
FAMILY_STYLES = (
    ('Intelligence spellblade', 'intelligence', 'sorcery_tool',
     ("Carian Knight's Sword", 'Moonveil', 'Lazuli Glintstone Sword', 'Sword of Light'),
     ('Astrologer\'s Staff', 'Glintstone Staff', 'Academy Glintstone Staff'),
     ('Glintstone Pebble', 'Carian Slicer'),
     'Use Pebble at range and the sword or Carian Slicer when enemies close in.'),
    ('Faith spellblade', 'faith', 'incantation_tool',
     ('Winged Scythe', 'Coded Sword', 'Cipher Pata', 'Treespear', 'Golden Halberd'),
     ('Finger Seal', "Godslayer's Seal"), ('Bestial Sling', 'Catch Flame'),
     'Use Bestial Sling to poke from range and Catch Flame between melee openings.'),
)


def contract(game):
    return {'schema': 'questlog.game-calculation-contract.v1', 'game': game,
            'operation': 'random-build', 'request_schema': CONVERGENCE_SCHEMA, 'persistent': False}


def allocations(origin, requirements, level, focus):
    base = origin.get('attributes') or origin
    stats = {key: base[key] for key in ATTRIBUTES}
    remaining = level - origin['level']
    for item in requirements:
        for key, minimum in item.items():
            name = ATTACK.get(key, key)
            if name not in stats or type(minimum) is not int or not 0 <= minimum <= 99:
                return None
            increase = max(0, minimum - stats[name])
            stats[name] += increase
            remaining -= increase
    if remaining < 0:
        return None
    goals = [('vigor', 25), ('mind', 16), ('endurance', 16), (focus, 30),
             ('vigor', 38), ('mind', 22), ('endurance', 20), (focus, 55),
             ('vigor', 60), ('mind', 35), ('endurance', 30)]
    for key, goal in goals + [(key, 99) for key in (focus, *ATTRIBUTES)]:
        increase = min(remaining, max(0, goal - stats[key]))
        stats[key] += increase
        remaining -= increase
    return None if remaining else stats


def choose_plans(rows, level, capacity, rng):
    valid = []
    for row in rows:
        if row['origin']['level'] > level:
            continue
        stats = allocations(row['origin'], row['requirements'], level, row['focus'])
        if stats is None:
            continue
        maximum = capacity[stats['endurance']]
        if sum(row['equipment_weight']) < .69 * maximum:
            valid.append({**row, 'stats': stats, 'capacity': maximum})
    rng.shuffle(valid)
    return valid


def full_build_minimums(level, style):
    # Reserve enough levels for the build to survive. Only full loadouts use
    # these planning floors; they are not additional item requirements.
    if level < 40:
        return {}
    reserve = {'vigor': min(40, 20 + (level - 40) // 4), 'endurance': 12}
    if style in {'caster', 'hybrid'}:
        reserve['mind'] = 13
    return reserve


def catalyst_matches_focus(profile, school):
    if not profile.get(school):
        return False
    scaling = profile.get('scaling', {})
    attribute = 'int' if school == 'sorcery_tool' else 'fai'
    return scaling.get(attribute, 0) > 0 and scaling[attribute] >= max(scaling.values(), default=0)


def talisman_prose(value):
    from html import unescape
    from django.utils.html import strip_tags

    return ' '.join(strip_tags(unescape(str(value or ''))).split())[:250]


def family_talisman_pool(game, regulation):
    from app.questlog_web.er_err_regulation_release import category_payload
    from app.questlog_web.er_err_talisman_release import talisman_records

    parameters = category_payload('er' if game == 'elden_ring' else 'err', 'talisman')['rows']
    groups = {row['id']: row['fields']['accessoryGroup'] for row in parameters
              if type(row['fields'].get('accessoryGroup')) is int}
    public_names = {row['name'].casefold(): row for row in talisman_records(game)}
    options = []
    for name, row in regulation['talismans'].items():
        catalog = public_names.get(name.casefold())
        identity = row['regulation_id']
        if not catalog or int(catalog['id']) != identity or identity not in groups:
            continue
        if effect := talisman_prose(catalog.get('description')):
            options.append((name, groups[identity] or ('unique', identity), effect))
    return options


def pick_talismans(pool, style, focus, rng, *, has_skill, chaos=False):
    if chaos:
        groups = {}
        for entry in pool:
            groups.setdefault(entry[1], []).append(entry)
        if len(groups) < 4:
            raise Denied('random_build_talismans_unavailable', 422)
        selected = [rng.choice(groups[group]) for group in rng.sample(list(groups), 4)]
        return [row[0] for row in selected], {row[0]: row[2] for row in selected}
    utility = re.compile(
        r'max(?:imum)? (?:hp|fp|stamina)|stamina recover|stamina regen|equip(?:ment)? load|'
        r'physical damage negation|damage taken|(?:restores?|replenishes?) (?:hp|fp)', re.I)
    matching_cast = (r'sorcer|casting time|cast speed|fp cost of spells|spell damage|'
                     r'potency of spells|intelligence' if focus == 'intelligence' else
                     r'incantation|casting time|cast speed|fp cost of spells|spell damage|potency of spells|faith')
    melee = r'charge(?:d)? attacks|jump(?:ing)? attacks|successive attacks|heavy attacks|final attack'
    if has_skill:
        melee += r'|attack power of skills|fp cost of skills|weapon skills'
    role = re.compile({
        'caster': matching_cast,
        'hybrid': matching_cast + '|' + melee,
        'melee': melee + '|' + focus,
        'ranged': r'arrows|bolts|projectile range|precision aim',
    }[style], re.I)
    risk = re.compile(
        r'(?:(?:increases?|raises?|more) (?:damage taken|damage received)|'
        r'lowers? (?:damage negation|defense|maximum|all defenses)|'
        r'(?:more|increased) damage taken|cost of (?:maximum|max) hp|while at (?:low|full) hp|'
        r'while (?:sneaking|crouch)|on (?:horseback|torrent)|barehanded)', re.I)
    options = [entry for entry in pool if not risk.search(entry[2])]
    center = [entry for entry in options if role.search(entry[2])]
    support = [entry for entry in options if utility.search(entry[2])]
    primary, utility_pool = center or support, support or center
    mix = [entry for entry in options if role.search(entry[2]) or utility.search(entry[2])]
    chosen, groups = [], set()
    for source in (primary, utility_pool, mix, mix):
        eligible = [entry for entry in source if entry[1] not in groups]
        if not eligible:
            eligible = [entry for entry in mix if entry[1] not in groups]
        if not eligible:
            raise Denied('random_build_talismans_unavailable', 422)
        item = rng.choice(eligible)
        chosen.append(item)
        groups.add(item[1])
    return [row[0] for row in chosen], {row[0]: row[2] for row in chosen}


def family_plans(regulation):
    for concept, focus, tool, weapons, catalysts, spells, rotation in FAMILY_STYLES:
        talisman = "Erdtree's Favor" if focus == 'faith' else 'Cerulean Amber Medallion'
        accessory = regulation['talismans'].get(talisman)
        spell_rows = [regulation['magic'].get(spell) for spell in spells]
        effect = 'hp' if focus == 'faith' else 'fp'
        if (not accessory or accessory.get('modifiers', {}).get(effect, 1) <= 1 or not all(spell_rows)
                or sum(row['slots'] for row in spell_rows) > 2):
            continue
        for weapon in weapons:
            primary = regulation['weapons'].get(weapon, {}).get('Standard')
            scaling_key = 'int' if focus == 'intelligence' else 'fai'
            if (not primary or primary.get('weapon_role') != 'melee'
                    or primary.get('scaling', {}).get(scaling_key, 0) <= 0):
                continue
            for catalyst in catalysts:
                secondary = regulation['weapons'].get(catalyst, {}).get('Standard')
                if not secondary or not secondary.get(tool):
                    continue
                for origin in regulation['classes']:
                    if origin[focus] < 10:
                        continue
                    yield {
                        'origin': origin, 'concept': concept, 'focus': focus, 'rotation': rotation,
                        'weapon': weapon, 'catalyst': catalyst, 'talismans': [talisman], 'spells': list(spells),
                        'talisman_reason': 'More HP for close-range trading.' if effect == 'hp' else 'More FP for repeated casts.',
                        'requirements': [primary['requirements'], secondary['requirements'],
                                         *(row['requirements'] for row in spell_rows)],
                        'equipment_weight': [primary['weight'], secondary['weight'], accessory['weight']],
                    }


def vanilla_family(game, owner, level, rng):
    from app.corvus_gateway.game_services import calculate
    from app.questlog_web.soulslike_database_release import _err_builder_regulation, _vanilla_builder_regulation

    regulation = (_err_builder_regulation if game == 'err' else _vanilla_builder_regulation)()
    capacities = [100] * 100 if game == 'err' else regulation['derived_curves']['endurance_equip_load']
    for plan in choose_plans(family_plans(regulation), level, capacities, rng)[:8]:
        remaining = plan['capacity'] * .69 - sum(plan['equipment_weight'])
        families = list(ARMOR_SETS[plan['focus']])
        rng.shuffle(families)
        armor = {}
        for family in families:
            if not all(name in regulation['armor'] for name in family):
                continue
            for slot, name in zip(ARMOR_SLOTS, family, strict=True):
                weight = regulation['armor'][name]['weight']
                if 0 < weight <= remaining:
                    armor[slot] = name
                    remaining -= weight
            if armor:
                break
        state = {**plan['stats'], 'class_name': plan['origin']['name'], 'total_level': level,
                 'rh1_weapon_name': plan['weapon'], 'rh1_affinity': 'Standard',
                 'lh1_weapon_name': plan['catalyst'], 'lh1_affinity': 'Standard',
                 'talisman_1_name': plan['talismans'][0], 'spells': plan['spells'],
                 **{slot + '_name': item for slot, item in armor.items()}}
        result = calculate(game, 'snapshot', {'snapshot': state}, owner)['result']
        values = result['calculated']
        equipped = values['weapon_ar']
        if (values['level'] == level and values['equip_load']['ratio'] is not None
                and 0 < values['equip_load']['ratio'] < .7
                and all(equipped.get(slot, {}).get('requirements_met') is True for slot in ('rh1', 'lh1'))):
            return {**plan, 'armor': list(armor.values()), 'version': regulation['regulation_version'],
                    'load_percent': values['equip_load']['ratio'] * 100, 'sheet_ar': equipped['rh1']['ar']}
    raise Denied('random_build_level_unavailable', 422)


def convergence_talismans(world, names):
    # One distinct, planner-supported effect per slot. These are goal-loadout
    # recommendations and require all three additional talisman slots unlocked.
    rows = world['loadout_catalog']['talismans']
    effects = {'1000': 'HP', '1010': 'FP', '1020': 'Stamina', '1030': 'capacity'}
    keys = list(effects)
    if any(key not in names or key not in rows or rows[key].get('passive', {}).get(effect, 1) <= 1
           for key, effect in effects.items()):
        raise Denied('random_build_talismans_unavailable', 422)
    if len({rows[key]['stack_group'] for key in keys}) != len(keys):
        raise Denied('random_build_talismans_unavailable', 422)
    return keys


def convergence_plans(world, regulation, names, requested_style):
    all_accessories = convergence_talismans(world, names['talismans']) if requested_style else None
    accessories = world['loadout_catalog']['talismans']
    weapon_rows = regulation['weapons']
    spell_rows = world['loadout_catalog']['spells']
    for origin in world['classes'].values():
        loadout = origin['loadout']
        primary_id, offhand_id = (str(loadout.get(slot)) for slot in ('weapon', 'left1'))
        primary = weapon_rows.get(primary_id)
        offhand = weapon_rows.get(offhand_id)
        primary_casts = primary and (primary.get('sorcery_tool') or primary.get('incantation_tool'))
        offhand_casts = offhand and (offhand.get('sorcery_tool') or offhand.get('incantation_tool'))
        candidates = []
        if primary and not primary_casts and not loadout.get('spell1'):
            style = 'ranged' if origin['name'] == 'Marksman' else 'melee'
            candidates.append((style, primary_id, None))
        if loadout.get('spell1') and (primary_casts or offhand_casts):
            caster_id = primary_id if primary_casts else offhand_id
            candidates.append(('caster', caster_id, None))
            if primary and not primary_casts and offhand_casts:
                candidates.append(('hybrid', primary_id, caster_id))
        for style, main, secondary in candidates:
            if ((requested_style or 'hybrid') not in (style, 'surprise')
                    or main not in names['weapons'] or not weapon_rows[main].get('name')):
                continue
            if secondary is not None and (secondary not in names['weapons'] or not weapon_rows[secondary].get('name')):
                continue
            cast = weapon_rows[secondary or main] if style in ('caster', 'hybrid') else None
            spells, memory = [], 0
            if cast:
                for slot, item in loadout.items():
                    key = str(item)
                    if not slot.startswith('spell') or key not in names['spells'] or key not in spell_rows:
                        continue
                    cost = spell_rows[key]['memory']
                    if len(spells) < 2 and memory + cost <= 2:
                        spells.append(key)
                        memory += cost
                if not spells:
                    continue
            focus = ('intelligence' if cast.get('sorcery_tool') else 'faith') if cast else ATTACK[
                max(weapon_rows[main]['scaling'], key=weapon_rows[main]['scaling'].get, default='str')]
            accessory_ids = all_accessories or (['1010'] if focus == 'intelligence' else ['1000'])
            weapon_ids = [main, *([secondary] if secondary else [])]
            rotation = {
                'caster': 'Cast from safe range and save stamina for dodges between openings.',
                'hybrid': 'Open with a spell, then use the weapon when enemies close in.',
                'melee': 'Punish openings with melee attacks and keep stamina for the next dodge.',
                'ranged': 'Use the bow from range and create space before the next shot.',
            }[style]
            yield {
                'origin': origin, 'concept': f"{origin['name']} {style}", 'style': style,
                'focus': focus, 'rotation': rotation, 'weapon': names['weapons'][main][0],
                'catalyst': names['weapons'][secondary][0] if secondary else
                            names['weapons'][main][0] if cast else '',
                'talismans': [names['talismans'][key][0] for key in accessory_ids],
                'talisman_reason': ('These improve HP, FP, stamina and equip load.' if all_accessories
                                    else 'More FP for spellcasting.' if focus == 'intelligence' else 'More HP.'),
                'spells': [names['spells'][key][0] for key in spells],
                'requirements': [*(weapon_rows[key]['requirements'] for key in weapon_ids),
                                 *(spell_rows[key]['requirements'] for key in spells)],
                'equipment_weight': [*(weapon_rows[key]['weight'] for key in weapon_ids),
                                     *(accessories[key]['weight'] for key in accessory_ids)],
                'selections': {'weapon': int(main), **({'left1': int(secondary)} if secondary else {}),
                               **{f'talisman{i}': int(key) for i, key in enumerate(accessory_ids, 1)},
                               **{f'spell{i}': int(key) for i, key in enumerate(spells, 1)}},
                'weapon_count': len(weapon_ids),
            }


RANGED_WEAPON_TYPES = {50, 51, 53, 55, 56}
NON_MELEE_WEAPON_TYPES = {0, 27, 33, 57, 59, 61, 65, 67, 69, 81}
CASTING_SCHOOLS = {'sorcery_tool': 'intelligence', 'incantation_tool': 'faith'}
PLAY_LOOPS = {
    'melee': 'Stay close, punish openings, and keep stamina in reserve for the next dodge.',
    'caster': 'Cast from safe range and save stamina to reposition between openings.',
    'ranged': 'Create space, fire during an opening, and move before the enemy closes in.',
    'hybrid': 'Open with a spell, then switch to the weapon when the enemy closes the gap.',
}


def convergence_spell_pools(world, profiles, names):
    """Use schools established by the mod's starting catalyst/spell pairs."""
    sources = {}
    for origin in world['classes'].values():
        loadout = origin['loadout']
        equipped = [profiles.get(str(item), {}) for slot, item in loadout.items()
                    if slot.startswith(('weapon', 'left', 'right'))]
        schools = {school for school in CASTING_SCHOOLS if any(weapon.get(school) for weapon in equipped)}
        if len(schools) != 1:
            continue
        for slot, item in loadout.items():
            key = str(item)
            if slot.startswith('spell') and key in names:
                sources.setdefault(key, set()).update(schools)
    return {school: sorted(key for key, found in sources.items() if found == {school})
            for school in CASTING_SCHOOLS}


def convergence_catalog_plans(world, regulation, names, presentation, level, requested, rng, *,
                              full=False, wanted='', skills=None, chaos=False):
    loadouts = world['loadout_catalog']
    profiles = {key: row for key, row in regulation['weapons'].items()
                if key in names['weapons'] and key in loadouts['weapons'] and row.get('name')}
    named_main = {key for key in profiles if names['weapons'][key][0].casefold() == wanted.casefold()}
    if wanted and not named_main:
        raise Denied('random_build_weapon_unavailable', 422)
    melee, ranged = [], []
    catalysts = {school: [] for school in CASTING_SCHOOLS}
    for key, row in profiles.items():
        native_type = presentation['weapons'].get(key, {}).get('type')
        if native_type in RANGED_WEAPON_TYPES:
            ranged.append(key)
        if (native_type is not None and native_type not in RANGED_WEAPON_TYPES | NON_MELEE_WEAPON_TYPES
                and not any(row.get(school) for school in CASTING_SCHOOLS)):
            melee.append(key)
        for school in CASTING_SCHOOLS:
            matches = catalyst_matches_focus(row, school) if full and not chaos else row.get(school)
            if matches:
                catalysts[school].append(key)
    spell_pools = convergence_spell_pools(world, profiles, names['spells'])
    origins = [row for row in world['classes'].values() if row['level'] <= level]
    accessories = loadouts['talismans']
    groups = [accessories[key]['stack_group'] for key in convergence_talismans(world, names['talismans'])]
    talisman_pools = [[key for key, row in accessories.items() if key in names['talismans']
                       and row.get('stack_group') == group and row.get('passive')] for group in groups]
    varied_talismans = []
    if full:
        descriptions = world['descriptions']['talismans']
        for key, row in accessories.items():
            if key in names['talismans'] and (effect := talisman_prose(descriptions.get(key))):
                group = row['stack_group']
                varied_talismans.append((key, group if group >= 0 else ('unique', key), effect))
    styles = STYLES if requested == 'surprise' else (requested,)
    for _ in range(192):
        if not origins:
            break
        style = rng.choice(styles)
        secondary = None
        spells = []
        if style in ('caster', 'hybrid'):
            schools = [school for school in catalysts if catalysts[school] and spell_pools[school]]
            if not schools:
                continue
            school = rng.choice(schools)
            tools = catalysts[school]
            if wanted and style == 'caster':
                tools = [key for key in tools if key in named_main]
                if not tools:
                    continue
            catalyst = rng.choice(tools)
            focus = CASTING_SCHOOLS[school]
            main = catalyst
            if style == 'hybrid':
                scaling = 'int' if focus == 'intelligence' else 'fai'
                suited = [key for key in melee if (not wanted or key in named_main)
                          and (chaos or profiles[key].get('scaling', {}).get(scaling, 0) > 0)]
                if not suited:
                    continue
                main, secondary = rng.choice(suited), catalyst
            options = spell_pools[school][:]
            rng.shuffle(options)
            memory = 0
            slots = 4 if full else 2
            for key in options:
                spell = loadouts['spells'].get(key)
                if spell and 0 < spell['memory'] <= slots - memory:
                    spells.append(key)
                    memory += spell['memory']
                if len(spells) == slots or memory == slots:
                    break
            if not spells:
                continue
        else:
            choices = ranged if style == 'ranged' else melee
            if wanted:
                choices = [key for key in choices if key in named_main]
            if not choices:
                continue
            main = rng.choice(choices)
            scaling = profiles[main].get('scaling', {})
            focus = ATTACK.get(max(scaling, key=scaling.get, default='str'), 'strength')
        weapons = [main, *([secondary] if secondary else [])]
        weapon_name = names['weapons'][main][0]
        requirements = [*(profiles[key]['requirements'] for key in weapons),
                        *(loadouts['spells'][key]['requirements'] for key in spells)]
        if full:
            has_skill = bool(skills.get(main) not in (None, '', 'No Skill'))
            talismans, effects = pick_talismans(varied_talismans, style, focus, rng,
                                                has_skill=has_skill, chaos=chaos)
            reserve = {} if chaos else full_build_minimums(level, style)
            allocation_requirements = [*requirements, reserve]
        else:
            talismans = [rng.choice(pool) for pool in talisman_pools]
            effects = {}
            allocation_requirements = requirements
        weight = sum(profiles[key]['weight'] for key in weapons) + sum(accessories[key]['weight'] for key in talismans)
        capacity_multiplier = prod(accessories[key]['passive'].get('capacity', 1) for key in talismans)
        fitting = []
        for origin in origins:
            starting = {names['weapons'][str(key)][0] for slot, key in origin['loadout'].items()
                        if slot.startswith(('weapon', 'left', 'right')) and str(key) in names['weapons']}
            if weapon_name in starting and not wanted:
                continue
            stats = allocations(origin, allocation_requirements, level, focus)
            if stats is None:
                continue
            capacity = world['equip_load_curve'][stats['endurance']] * capacity_multiplier
            if 0 < weight < (.99 if chaos else .69) * capacity:
                fitting.append((origin, stats, capacity))
        if not fitting:
            continue
        if not chaos:
            fitting.sort(key=lambda entry: entry[0]['attributes'][focus], reverse=True)
        origin, stats, capacity = rng.choice(fitting if chaos else fitting[:6])
        yield {
            'origin': origin, 'stats': stats, 'capacity': capacity,
            'concept': f'{focus.title()} {style}', 'style': style,
            'focus': focus, 'rotation': PLAY_LOOPS[style], 'weapon': weapon_name,
            'catalyst': names['weapons'][catalyst][0] if spells else '',
            'talismans': [names['talismans'][key][0] for key in talismans],
            'talisman_reason': ('The talisman effects above show what this roll actually gives you.' if chaos else
                                'The talismans support this playstyle and add utility.'
                                if full else 'These improve HP, FP, stamina and equip load.'),
            'talisman_effects': {names['talismans'][key][0]: value for key, value in effects.items()},
            'spells': [names['spells'][key][0] for key in spells],
            'equipment_weight': [weight], 'weapon_count': len(weapons),
            'requirements': requirements,
            'selections': {'weapon': int(main), **({'left1': int(secondary)} if secondary else {}),
                           **{f'talisman{i}': int(key) for i, key in enumerate(talismans, 1)},
                           **{f'spell{i}': int(key) for i, key in enumerate(spells, 1)}},
        }


def convergence(user, level, rng, style, *, full=False, weapon='', chaos=False):
    from app.elden_ring_convergence import catalog, planner, research, views as game

    for category in ('builder', 'classes', 'weapons', 'armor', 'spells', 'talismans'):
        research.authorize(user, research.category_path(category))
    regulation = game.calculation_data()
    world = game.world_data()
    names = {key: catalog.named_records(key) for key in ('weapons', 'armor', 'talismans', 'spells')}
    from itertools import islice

    if style:
        skills = catalog.weapon_skills() if full else None
        plans = convergence_catalog_plans(world, regulation, names, catalog.presentation(), level, style, rng,
                                          full=full, wanted=weapon, skills=skills, chaos=chaos)
    else:
        plans = choose_plans(convergence_plans(world, regulation, names, None),
                             level, world['equip_load_curve'], rng)
    armor_rows = world['loadout_catalog']['armor']
    for plan in islice(plans, 12):
        remaining = plan['capacity'] * (.99 if chaos else .69) - sum(plan['equipment_weight'])
        armor = {}
        for slot, slot_id in game.ARMOR_SLOTS.items():
            starter = str(plan['origin']['loadout'].get(slot))
            choices = ([key for key, row in armor_rows.items() if row['slot'] == slot_id and key != starter
                        and key in names['armor'] and 0 < row['weight'] <= remaining / (4 - slot_id)]
                       if style else [starter])
            if choices:
                key = rng.choice(choices) if style else choices[0]
                weight = armor_rows.get(key, {}).get('weight', 0)
                if key in names['armor'] and 0 < weight <= remaining:
                    armor[slot] = int(key)
                    remaining -= weight
        form = game.CalculatorForm({**plan['stats'], **armor, **plan['selections'], 'upgrade': 0,
                                    'origin': str(plan['origin']['id']), 'boss_cycle': 'base'})
        if not form.is_valid():
            continue
        result = planner.analyze_loadout(form.cleaned_data)
        if (result['level'] == level and len(result['analyses']) == plan['weapon_count'] and not result['errors']
                and all(row['requirements_met'] for row in result['analyses'])
                and (not full or len(armor) == 4)
                and result['memory'] <= (4 if full else 2)
                and 0 < result['load_percent'] < (100 if chaos else 70)):
            armor_names = {slot: names['armor'][str(value)][0] for slot, value in armor.items()}
            output = {**plan, 'armor': list(armor_names.values()),
                      'version': game.CONVERGENCE_VERSION, 'load_percent': result['load_percent'],
                      'sheet_ar': result['analyses'][0]['total_sheet_ar']}
            if full:
                native_skill = skills.get(str(plan['selections']['weapon']))
                # Upgradeable Spirit Ash identity is pinned. This source does not
                # establish its summon cost, so keep that field explicitly unknown.
                spirit_names = {key: world['names']['goods'].get(key) for key in world['spirit_upgrades']}
                spirits = sorted({name for name in spirit_names.values() if name and not name.startswith('[')})
                output['details'] = build_details(
                    output, armor_names, result['memory'], native_skill,
                    rng.choice(spirits) if spirits else '', None)
            return output
    raise Denied('random_build_level_unavailable', 422)


def build_details(plan, armor, memory, skill, spirit, fp_cost):
    armor_slots = {'helm': 'head', 'gauntlet': 'hands', 'leg': 'legs'}
    requirements = {}
    for row in plan['requirements']:
        for key, value in row.items():
            attribute = ATTACK.get(key, key)
            if value:
                requirements[attribute] = max(value, requirements.get(attribute, 0))
    if skill == 'No Skill':
        skill = None
    return {
        'armor': {armor_slots.get(slot, slot): name for slot, name in armor.items()},
        'memory_slots': memory,
        'minimum_stats': requirements,
        'ash_of_war': {'name': skill or '', 'assignment': 'native' if skill else 'unavailable'},
        'spirit_ash': {'name': spirit, 'fp_cost': fp_cost},
        'talisman_effects': plan['talisman_effects'],
    }


def catalog_spell_schools(game):
    from app.alfador_tracker.database import session
    from sqlalchemy import text

    with session() as db:
        catalog = dict(db.execute(text(
            "SELECT name, spell_type FROM sl_spells WHERE game='elden_ring'")).all())
        if game == 'err':
            catalog.update(db.execute(text("SELECT name, spell_type FROM sl_err_spells")).all())
    return {name: ('sorcery_tool' if kind.casefold().startswith('sorc') else 'incantation_tool')
            for name, kind in catalog.items()
            if isinstance(kind, str) and kind.casefold().startswith(('sorc', 'incant'))}


def reforged_recommendations(plan):
    from html import unescape

    from django.utils.html import strip_tags
    from app.corvus_gateway.build_audit import _curios_section, _err_site_catalog

    def prose(value, maximum=480):
        return ' '.join(strip_tags(unescape(str(value or ''))).split())[:maximum]

    def entries(value):
        return [line for item in value if (line := prose(item, 140))][:4] if isinstance(value, list) else []

    style, focus = plan['style'], plan['focus']
    major_name, minor_name, curio_name = {
        'caster': (
            'Sorcerer' if focus == 'intelligence' else 'Cleric',
            'Sage', 'Studied Academy Curio',
        ),
        'hybrid': ('Adherent' if focus == 'faith' else 'Sorcerer', 'Spellsword', 'Lazuli Academy Curio'),
        'ranged': ('Ranger', 'Godslayers', "Physician's Equivalent Curio"),
        'melee': ('Veteran', 'Ranger', "Physician's Equivalent Curio"),
    }[style]
    # Lazuli rewards using weapon skills after a cast. With no verified skill
    # on the weapon, the Academy branch that supports casting has a clear use.
    if style == 'hybrid' and not plan['details']['ash_of_war']['name']:
        curio_name = 'Studied Academy Curio'
    fortunes = {row['name']: row for row in _err_site_catalog('fortunes')}
    major_row, minor_row = fortunes.get(major_name, {}), fortunes.get(minor_name, {})
    major = ({'name': major_name, 'benefits': entries(major_row.get('buffs')),
              'tradeoffs': entries(major_row.get('drawbacks'))}
             if major_row.get('available_as_major') else None)
    minor = ({'name': minor_name, 'effect': prose(minor_row.get('minor_effects'))}
             if major and major_row['fortune_type'] != 'basic'
             and minor_row.get('available_as_minor') and minor_name != major_name else None)

    curio = None
    for row in _curios_section({}, ())['candidates']:
        for choice in row['choices']:
            if choice['name'] == curio_name:
                curio = {'name': curio_name, 'trigger': prose(row['trigger']),
                         'effect': prose(choice['deterministic_effect'])}

    runes = {row['name']: row for row in _err_site_catalog('runeforging')
             if not row.get('ng_plus_only')}
    goals = (
        (f'Grafted {focus.title()}', 'Supports the build’s main damage stat.'),
        ('Cradled Consumption', 'Reduces spell FP costs over repeated casts.')
        if style in ('caster', 'hybrid') else
        ('Scarlet Persistence', 'Helps recover stamina between attacks and dodges.'),
    )
    forging = []
    for name, reason in goals:
        row = runes.get(name, {})
        if not row.get('effect'):
            continue
        forging.append({'name': name, 'effect': prose(row['effect']),
                        'great_rune': prose(row.get('great_rune'), 120), 'reason': reason})
    return {'major': major, 'minor': minor, 'curio': curio, 'runeforging': forging}


def family_full(game, owner, level, rng, requested, wanted, *, chaos=False):
    from app.corvus_gateway.game_services import calculate
    from app.questlog_web.soulslike_database_release import _err_builder_regulation, _vanilla_builder_regulation
    from app.questlog_web.views_pages import (
        _builder_name_key, _SOULSLIKE_AOW_REGULATION_PATH, _weapon_aow_regulation_entries,
    )

    regulation = (_err_builder_regulation if game == 'err' else _vanilla_builder_regulation)()
    weapons = {name: variants['Standard'] for name, variants in regulation['weapons'].items()
               if name and 'Standard' in variants and variants['Standard'].get('weapon_role')}
    if wanted and not any(wanted.casefold() == name.casefold() for name in weapons):
        raise Denied('random_build_weapon_unavailable', 422)
    if game == 'err':
        native_skills = _weapon_aow_regulation_entries(game)
    else:
        import json
        # The shared helper also opens Reforged's cost overlay. ER only needs
        # the vanilla weapon-rule section of the same pinned source.
        with _SOULSLIKE_AOW_REGULATION_PATH.open(encoding='utf-8') as source:
            rules = json.load(source)['games']['elden_ring']['weapon_rules']
        native_skills = {_builder_name_key(name): row for name, row in rules.items()}
    spells = regulation['magic']
    schools = catalog_spell_schools(game)
    spell_pools = {school: [name for name in spells if schools.get(name) == school and 0 < spells[name]['slots'] <= 4]
                   for school in CASTING_SCHOOLS}
    casting_tools = {school: [name for name, row in weapons.items()
                              if (row.get(school) if chaos else catalyst_matches_focus(row, school))]
                     for school in CASTING_SCHOOLS}
    styles = STYLES if requested == 'surprise' else (requested,)
    types = {style: [] for style in STYLES}
    for name, row in weapons.items():
        if wanted and name.casefold() != wanted.casefold():
            continue
        role = row['weapon_role']
        if role in ('melee', 'ranged'):
            types[role].append(name)
        if role == 'melee' and (chaos or any(row.get('scaling', {}).get(key, 0) > 0 for key in ('int', 'fai'))):
            types['hybrid'].append(name)
        if any(name in casting_tools[school] and spell_pools[school] for school in CASTING_SCHOOLS):
            types['caster'].append(name)
    styles = [style for style in styles if types[style]]
    if not styles:
        raise Denied('random_build_level_unavailable', 422)
    talismans = regulation['talismans']
    varied_talismans = family_talisman_pool(game, regulation)
    origins = [row for row in regulation['classes'] if row['level'] <= level]
    armor_rows = regulation['armor']
    capacities = regulation['derived_curves'].get('endurance_equip_load', [100] * 100)
    tested = 0
    for _ in range(192):
        style = rng.choice(styles)
        primary = rng.choice(types[style])
        main = weapons[primary]
        secondary = ''
        selected_spells = []
        memory = 0
        focus = ATTACK.get(max(main['scaling'], key=main['scaling'].get, default='str'), 'strength')
        if style in ('caster', 'hybrid'):
            options = [school for school in CASTING_SCHOOLS if spell_pools[school]
                       and casting_tools[school] and (
                           primary in casting_tools[school] if style == 'caster' else
                           chaos or main['scaling'].get('int' if school == 'sorcery_tool' else 'fai', 0) > 0)]
            if not options:
                continue
            school = rng.choice(options)
            focus = CASTING_SCHOOLS[school]
            if style == 'hybrid':
                secondary = rng.choice(casting_tools[school])
            for name in rng.sample(spell_pools[school], min(12, len(spell_pools[school]))):
                cost = spells[name]['slots']
                if memory + cost <= 4:
                    memory += cost
                    selected_spells.append(name)
        profiles = [main, *([weapons[secondary]] if secondary else [])]
        requirements = [*(row['requirements'] for row in profiles),
                        *(spells[name]['requirements'] for name in selected_spells)]
        allocation_requirements = requirements if chaos else [*requirements, full_build_minimums(level, style)]
        fitting = []
        for origin in origins:
            if stats := allocations(origin, allocation_requirements, level, focus):
                fitting.append((origin, stats))
        if not fitting:
            continue
        if not chaos:
            fitting.sort(key=lambda entry: entry[0][focus], reverse=True)
        origin, stats = rng.choice(fitting if chaos else fitting[:6])
        skill = (native_skills.get(_builder_name_key(primary), {}).get('native_skill') or {}).get('name')
        talisman_names, effects = pick_talismans(varied_talismans, style, focus, rng,
                                                has_skill=bool(skill and skill != 'No Skill'), chaos=chaos)
        capacity = capacities[stats['endurance']] * prod(talismans[name]['equip_load_mult']
                                                        for name in talisman_names)
        budget = capacity * (.99 if chaos else .69) - sum(row['weight'] for row in profiles)
        budget -= sum(talismans[name]['weight'] for name in talisman_names)
        armor = {}
        for index, slot in enumerate(ARMOR_SLOTS):
            pool = [name for name, row in armor_rows.items() if row['type'] == slot
                    and 0 < row['weight'] <= budget / (4 - index)]
            if pool:
                name = rng.choice(pool)
                armor[slot] = name
                budget -= armor_rows[name]['weight']
        if len(armor) != 4:
            continue
        state = {**stats, 'class_name': origin['name'], 'total_level': level,
                 'rh1_weapon_name': primary, 'rh1_affinity': 'Standard', 'spells': selected_spells,
                 **{f'talisman_{i}_name': name for i, name in enumerate(talisman_names, 1)},
                 **{slot + '_name': name for slot, name in armor.items()}}
        if secondary:
            state.update(lh1_weapon_name=secondary, lh1_affinity='Standard')
        values = calculate(game, 'snapshot', {'snapshot': state}, owner)['result']['calculated']
        tested += 1
        equipped = values['weapon_ar']
        ratio = values['equip_load']['ratio']
        if (values['level'] == level and ratio is not None and 0 < ratio < (1 if chaos else .7)
                and all(equipped.get(slot, {}).get('requirements_met') is True
                        for slot in (('rh1', 'lh1') if secondary else ('rh1',)))):
            fp = values['resources']['fp']
            spirits = [(name, row['fp_cost']) for name, row in regulation['spirit_ashes'].items()
                       if name and not name.rsplit(' ', 1)[-1].isdigit()
                       and row.get('cost_regulation_verified') and row.get('fp_cost') is not None
                       and 0 < row['fp_cost'] <= fp and not row.get('hp_cost')]
            spirit, fp_cost = rng.choice(spirits) if spirits else ('', None)
            plan = {
                'origin': origin, 'stats': stats, 'concept': f'{focus.title()} {style}', 'style': style,
                'focus': focus, 'rotation': PLAY_LOOPS[style], 'weapon': primary,
                'catalyst': (secondary or primary) if selected_spells else '', 'spells': selected_spells,
                'talismans': talisman_names, 'talisman_effects': effects,
                'talisman_reason': ('The talisman effects above show what this roll actually gives you.' if chaos
                                    else 'The talismans support this playstyle and add utility.'),
                'armor': list(armor.values()), 'version': regulation['regulation_version'],
                'load_percent': ratio * 100, 'sheet_ar': equipped['rh1']['ar'], 'requirements': requirements,
            }
            plan['details'] = build_details(plan, armor, memory, skill, spirit, fp_cost)
            if game == 'err':
                plan['details']['reforged'] = reforged_recommendations(plan)
            return plan
        if tested >= 8:
            break
    raise Denied('random_build_level_unavailable', 422)


def roll(game, user, owner, payload, *, rng=None):
    from jsonschema import Draft202012Validator

    if not Draft202012Validator(CONVERGENCE_SCHEMA).is_valid(payload):
        raise Denied('invalid_calculation_input')
    level = payload.get('level', 60)
    full = payload.get('full', False)
    style = payload.get('style')
    chaos = payload.get('chaos', False)
    wanted = payload.get('weapon', '').strip().replace('’', "'")
    if ((wanted and not full) or (not full and style and game != 'elden_ring_convergence')
            or (chaos and (not full or wanted))):
        raise Denied('invalid_calculation_input')
    if full and not style:
        style = 'surprise'
    rng = rng if rng is not None else Random()

    def generate():
        if game == 'elden_ring_convergence':
            plan = convergence(user, level, rng, style, full=full, weapon=wanted, chaos=chaos)
        elif full:
            plan = family_full(game, owner, level, rng, style, wanted, chaos=chaos)
        else:
            plan = vanilla_family(game, owner, level, rng)
        output = {key: plan[key] for key in ('version', 'concept', 'focus', 'rotation', 'stats', 'weapon',
                   'catalyst', 'armor', 'talismans', 'talisman_reason', 'spells', 'load_percent', 'sheet_ar')}
        if style:
            output['style'] = plan['style']
        if full:
            output['details'] = plan['details']
        return {'schema': 'questlog.random-build.v1', 'game': game, 'class': plan['origin']['name'],
                'starting_level': plan['origin']['level'], 'level': level, 'upgrade': 0,
                **output, 'persistent': False}

    result = generate()
    if chaos:
        alternatives = []
        seen = {result['weapon'].casefold()}
        for _ in range(3):
            try:
                candidate = generate()
            except Denied as exc:
                if exc.code != 'random_build_level_unavailable':
                    raise
                break
            key = candidate['weapon'].casefold()
            if key not in seen:
                alternatives.append(candidate)
                seen.add(key)
            if len(alternatives) == 2:
                break
        result['alternatives'] = alternatives
    return result
