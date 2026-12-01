"""Closed, non-saving access to the existing Convergence calculations."""
from app.alfador_ai.protocol import Denied
from app.corvus_gateway import game_services as native

from . import catalog, planner, research, views as game


def snapshot_schema():
    form = game.CalculatorForm()
    properties = {}
    for name, field in form.fields.items():
        if name in {'origin', 'boss', 'boss_cycle'}:
            properties[name] = {'type': 'string', 'enum': [value for value, _ in field.choices]}
        else:
            properties[name] = {'type': 'integer', 'minimum': field.min_value,
                                'maximum': field.max_value}
    return {'type': 'object', 'additionalProperties': False, 'properties': properties,
            'required': [*game.ATTRIBUTES, 'upgrade']}


def comparison_schema():
    return {'type': 'object', 'additionalProperties': False,
            'properties': {'category': {'enum': sorted(catalog.PUBLIC_CATEGORIES - {
                'classes', 'bosses', 'shops'})},
                           'left': {'type': 'integer', 'minimum': 1, 'maximum': 2147483647},
                           'right': {'type': 'integer', 'minimum': 1, 'maximum': 2147483647}},
            'required': ['category', 'left', 'right']}


def execute_calculation(user, operation, arguments):
    native.exact(arguments, {'calculation'} if operation == 'contract' else {'calculation', 'payload'},
                 {'calculation'} if operation == 'contract' else {'calculation', 'payload'})
    name = arguments['calculation']
    if name not in research.CALCULATIONS:
        raise Denied('unsupported_calculation', 404)
    research.authorize(user, research.category_path('builder' if name == 'snapshot' else 'compare'))
    schema = snapshot_schema() if name == 'snapshot' else comparison_schema()
    detail = {'game': game.GAME_KEY, 'version': game.CONVERGENCE_VERSION, 'calculation': name}
    if operation == 'contract':
        return {'schema': 'questlog.game-calculation-contract.v1', **detail,
                'input_schema': schema, 'persistent': False}
    from jsonschema import Draft202012Validator

    payload = arguments['payload']
    if not Draft202012Validator(schema).is_valid(payload):
        raise Denied('invalid_calculation_input')
    if name == 'snapshot':
        # Enforce the same category restrictions for explicit selections as
        # for direct reads, and keep the planner form as the math authority.
        for slot, (_, category) in game.EQUIPMENT_SLOTS.items():
            if slot in payload:
                research.authorize(user, research.category_path(
                    'ashes' if category == 'skills' else category))
                if str(payload[slot]) not in catalog.named_records(category):
                    raise Denied('record_not_found', 404)
        for field, category in (('origin', 'classes'), ('boss', 'bosses')):
            if payload.get(field):
                research.authorize(user, research.category_path(category))
        form = game.CalculatorForm(payload)
        if not form.is_valid():
            raise Denied('invalid_calculation_input')
        data = planner.analyze_loadout(form.cleaned_data)
    else:
        category = payload['category']
        research.authorize(user, research.category_path(category))
        source = catalog.source_category(category)
        left = catalog.named_records(source).get(str(payload['left']))
        right = catalog.named_records(source).get(str(payload['right']))
        if left is None or right is None:
            raise Denied('record_not_found', 404)
        labels = (game.CATEGORIES | game.EXTRA_CATEGORIES)[source][2]
        data = {'category': category, 'left': {'id': payload['left'], 'name': left[0]},
                'right': {'id': payload['right'], 'name': right[0]},
                'base_stats': [{'field': field, 'left': a, 'right': b}
                               for field, a, b in zip(labels, left[1][1:], right[1][1:], strict=True)]}
    return {'schema': 'questlog.game-calculation.v1', **detail, 'data': data, 'persistent': False}
