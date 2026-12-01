"""Convergence adapters for the canonical QuestLog build planner."""
from collections import Counter
from functools import lru_cache
import json
import math
from urllib.parse import urlencode

from django.http import Http404, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .links import route
from . import catalog, views as game

WEAPONS = {'rh1': 'weapon', 'rh2': 'right2', 'rh3': 'right3',
           'lh1': 'left1', 'lh2': 'left2', 'lh3': 'left3'}
ARMOR = {'helm': 'head', 'chest': 'chest', 'gauntlets': 'hands', 'legs': 'legs'}
SPELLS = tuple(f'spell{i}' for i in range(1, 13))
SLOTS = WEAPONS | ARMOR | {f'talisman{i}': f'talisman{i}' for i in range(1, 5)} | dict(zip(SPELLS, SPELLS))
LEGACY_KEYS = {*game.ATTRIBUTES, *game.EQUIPMENT_SLOTS, *game.SECONDARY_UPGRADES,
               'origin', 'weapon', 'upgrade', 'boss', 'boss_cycle', 'slot', 'item', 'edit', 'revision', 'calculate'}


def builder_url(fields=None):
    return route('questlog_web_soulslike_builder') + '?' + urlencode({'game': game.GAME_KEY, **(fields or {})})


@require_GET
@never_cache
def legacy(request):
    return redirect(builder_url({key: request.GET[key] for key in request.GET.keys() & LEGACY_KEYS}))


@lru_cache(maxsize=1)
def weapon_families():
    profiles = game.calculation_data()['weapons']
    valid = catalog.named_records('weapons')
    origins = game.world_data()['loadout_catalog']['weapons']
    groups = {}
    for key, (name, _) in valid.items():
        if key not in profiles:
            continue
        group = str(origins.get(key, {}).get('weapon_origin') or key)
        if group not in profiles or group not in valid:
            group = key
        groups.setdefault(group, {})[key] = name
    return groups, {member: group for group, members in groups.items() for member in members}


def upgrade_field(slot):
    return 'upgrade' if slot == 'weapon' else slot + '_upgrade'


def seed_builder(request):
    params = {name: game.CalculatorForm.base_fields[name].initial for name in game.ATTRIBUTES}
    origin = game.world_data()['classes'].get(request.GET.get('origin'))
    if origin:
        params.update(origin=origin['id'], **origin['attributes'], **origin['loadout'])
    params.update({key: request.GET[key] for key in request.GET.keys() & LEGACY_KEYS})
    editing = {}
    if token := request.GET.get('edit'):
        if not request.web_user or len(token) > 100:
            raise Http404('Unknown Convergence build')
        with game.get_db_session() as db:
            row = game.owner_build(db, request.web_user.id, token)
            if not row or row['catalog_release_id'] != game.BUILD_RELEASE or row['schema_version'] != 1:
                raise Http404('Unknown Convergence build')
            revision = game.current_revision(db, row['id'])
        params = json.loads(row['payload_json'])
        editing = {'token': token, 'revision': revision, 'name': row['name'], 'public': bool(row['is_public']),
                   'historyUrl': route('questlog_web_convergence_build_history', args=[token])}
    elif params.get('slot') in game.LOADOUT_SLOTS and params.get('item'):
        params[params['slot']] = params['item']
    groups, reverse_index = weapon_families()
    slots = {key: str(params.get(value) or '') for key, value in SLOTS.items()}
    affinities = {}
    for slot in WEAPONS:
        selected = slots[slot]
        base = reverse_index.get(selected, selected)
        slots[slot] = base
        affinities[slot] = next((label for label, key in variant_map(groups.get(base, {})).items()
                                 if key == selected), 'Standard')
    slots = {key: f'{game.EQUIPMENT_SLOTS[SLOTS[key]][1]}:{value}' if value else ''
             for key, value in slots.items()}
    root = route('questlog_web_database_convergence')
    return {
        'game': game.GAME_KEY, 'class': 'classes:' + str(params['origin']) if params.get('origin') else '',
        'stats': {name: params.get(name, game.CalculatorForm.base_fields[name].initial) for name in game.ATTRIBUTES},
        'slots': slots, 'upgrades': {key: params.get(upgrade_field(value), 0) for key, value in WEAPONS.items()},
        'affinities': affinities, 'boss': 'bosses:' + params['boss'] if params.get('boss') else '',
        'cycle': params.get('boss_cycle', 'base'),
        'name': editing.get('name', ''), 'editing': editing,
        'config': {
            'label': 'Elden Ring The Convergence', 'version': game.CONVERGENCE_VERSION,
            'databaseUrl': root, 'catalogUrl': route('questlog_web_convergence_planner_catalog'),
            'analysisUrl': route('questlog_web_convergence_planner_analysis'),
            'saveUrl': route('questlog_web_convergence_save_build') if request.web_user else '',
            'savedUrl': route('questlog_web_convergence_saved_builds'), 'csrf': get_token(request) if request.web_user else '',
            'spellSlots': SPELLS,
        },
    }


@require_GET
@never_cache
def builder(request, context):
    return render(request, 'questlog_web/soulslike_builder.html', {
        **context, 'builder_game': game.GAME_KEY, 'catalog_builder_mode': True,
        'builder_label': 'Elden Ring The Convergence', 'catalog_builder_seed': seed_builder(request),
        'convergence_saved_url': route('questlog_web_convergence_saved_builds'),
    })


def variant_map(members):
    counts = Counter(members.values())
    return {label if counts[label] == 1 else f'{label} #{key}': key for key, label in members.items()}


@lru_cache(maxsize=1)
def projected_catalog():
    groups, reverse_index = weapon_families()
    profiles = game.calculation_data()['weapons']
    weapons = []
    for base, members in groups.items():
        name = members[base]
        variants = variant_map(members)
        weapons.append({'stable_id': 'weapons:' + base, 'name': name, 'detail_url': catalog.detail_url('weapons', base),
                        'image_url': catalog.item_icon('weapons', base),
                        'available_affinities': list(variants), 'variant_ids': variants,
                        'affinity_upgrades': {label: list(range(profiles[key]['max_upgrade'] + 1)) for label, key in variants.items()},
                        'upgrades': list(range(profiles[base]['max_upgrade'] + 1))})
    weapon_index = {row['stable_id']: row for row in weapons}
    classes = []
    for row in game.world_data()['classes'].values():
        equipment = []
        for slot, identifier in row['loadout'].items():
            frontend = next((key for key, value in SLOTS.items() if value == slot), None)
            if frontend:
                ident = str(identifier)
                base = reverse_index.get(ident, ident) if frontend in WEAPONS else ident
                stable = f'{game.EQUIPMENT_SLOTS[slot][1]}:{base}'
                weapon = weapon_index.get(stable)
                affinity = next((label for label, key in weapon['variant_ids'].items() if key == ident), '') if weapon else ''
                equipment.append({'slot': frontend, 'stable_id': stable, 'affinity': affinity})
        classes.append({'stable_id': 'classes:' + str(row['id']), 'name': row['name'], 'level': row['level'], **row['attributes'],
                        'starting_equipment': equipment,
                        'detail_url': route('questlog_web_convergence_class', args=[row['id']])})
    world_bosses = game.world_data()['bosses']
    return {
        'weapons': sorted(weapons, key=lambda row: row['name'].casefold()),
        'classes': sorted(classes, key=lambda row: row['name'].casefold()),
        'armor': [dict(row, stable_id='armor:' + str(row['id']), type=slot) for row in catalog.catalog_rows('armor')
                  if (slot := {'Head': 'head', 'Chest': 'body', 'Hands': 'arms', 'Legs': 'legs'}.get(row['type']))],
        **{key: [dict(row, stable_id=key + ':' + str(row['id'])) for row in catalog.catalog_rows(key)]
           for key in ('talismans', 'spells')},
        'bosses': [{'stable_id': 'bosses:' + row['key'], 'name': row['name'], 'detail_url': row['detail_url'],
                    'cycles': list(world_bosses[row['key']].get('scaling', {}))}
                   for row in catalog.catalog_rows('bosses') if world_bosses[row['key']]['stance']],
    }


@require_GET
def data(request):
    return JsonResponse(projected_catalog())


@require_GET
def analysis(request):
    if len(request.META.get('QUERY_STRING', '')) > 8192:
        return JsonResponse({'error': 'Too many planner inputs.'}, status=400)
    form = game.CalculatorForm(request.GET)
    if not form.is_valid():
        return JsonResponse({'errors': [message for field in form.errors.values() for message in field]}, status=400)
    return JsonResponse(analyze_loadout(form.cleaned_data))


def analyze_loadout(params):
    regulation = game.calculation_data()
    summary = game.loadout_summary(params)
    analyses = []
    for frontend, slot in WEAPONS.items():
        if not (identity := params.get(slot)):
            continue
        profile = regulation['weapons'].get(str(identity))
        if profile is None:
            continue
        upgrade = params.get(upgrade_field(slot)) or 0
        result = game.weapon_sheet(regulation, profile, params, upgrade)
        analyses.append({'slot': frontend.upper(), 'name': profile['name'], 'database_url': catalog.detail_url('weapons', identity),
                         'total_sheet_ar': result['ar'], **{key: result[key] for key in
                             ('upgrade_level', 'sorcery_scaling', 'incantation_scaling', 'status_buildup', 'requirements_met')}})
    resources = {label: math.floor(regulation['derived_curves'][curve][params[attr]] * summary['resource_multipliers'].get(label, 1))
                 for label, curve, attr in (('HP', 'vigor_hp', 'vigor'), ('FP', 'mind_fp', 'mind'),
                                             ('Stamina', 'endurance_stamina', 'endurance'))}
    origin = game.world_data()['classes'].get(params['origin'])
    boss = game.world_data()['bosses'].get(params['boss'])
    phases = []
    if boss:
        cycle = params['boss_cycle']
        data = boss['scaling'][cycle] if cycle != 'base' else boss
        phases.append({'name': boss['name'], 'ordinal': boss.get('phase', 1), 'hp': data.get('hp', boss['base_hp']),
                       'stance': boss['stance'], 'defenses': [{'name': kind.title(), 'value': defense} for kind, defense, _ in data['defenses']],
                       'negation': [{'name': kind.title(), 'value': negation} for kind, _, negation in data['defenses']],
                       'status_resistance': dict(boss['resistances'])})
    combat = route('questlog_web_convergence_combat_calculator') + '?' + urlencode(
        {'calculate': 1, **{key: val for key, val in params.items() if val is not None}})
    armor = catalog.presentation()['armor']
    return {'analyses': analyses, 'level': origin['level'] + sum(params[key] - origin['attributes'][key] for key in game.ATTRIBUTES) if origin else None,
                         'total_weight': summary['weight'], 'capacity': summary['capacity'], 'memory': summary['memory'],
                         'load_percent': summary['percent'], 'armor_negation': summary['armor_negation'],
                         'armor_poise': round(sum(armor.get(str(params.get(slot)), {}).get('poise', 0) for slot in game.ARMOR_SLOTS), 2),
                         'resources': resources, 'boss_phases': phases, 'combat_url': combat,
                         'errors': [f'{name}: ' + ', '.join(f'{attr.title()} {minimum}' for attr, minimum in needed)
                                    for name, needed in summary['spell_requirements']]}
