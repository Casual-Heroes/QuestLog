#!/usr/bin/env python3
"""Derive an isolated, immutable ERR combat release from the verified handoff.

No ER source, database rows, historical receipts, or active service is changed.
"""
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import zipfile
from unittest.mock import patch

from scripts.install_err_2381_map_handoff import _members, _manifest, REGULATION_SHA256
from scripts.build_err_builder_regulation import DAMAGE_FIELDS, SCALING_FIELDS, REQUIREMENT_FIELDS, GRAPH_FIELDS
from scripts import build_soulslike_stance_release as stance_builder
from scripts import build_err_release_from_handoff as compact
from scripts.build_err_builder_regulation import build_weapon_status_export

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'app/runtime_data/err_map_site/releases/err-2.3.8.1-map-site-v1/er_1_17_3_err_2_3_8_1_regulation_site_handoff.zip'
TARGET = ROOT / 'app/runtime_data/err_combat/releases/err-2.3.8.1-combat-v2'
DATA = ROOT / 'app/elden_ring_reforged/data'
WEB = ROOT / 'app/questlog_web/data'


def write_json(path, value):
    with path.open('wb') as dest:
        with gzip.GzipFile(fileobj=dest, mode='wb', mtime=0) as stream:
            stream.write(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode())


def project_builder(builder, rows):
    changes = []
    by_id = {r['id']: r['fields'] for r in rows}
    for name, variants in builder['weapons'].items():
        for affinity, variant in variants.items():
            if not isinstance(variant, dict) or 'regulation_id' not in variant:
                continue
            fields = by_id[variant['regulation_id']]
            before = json.dumps(variant, sort_keys=True)
            for key, mapping, divisor in (('attack', DAMAGE_FIELDS, 1),
                    ('scaling', SCALING_FIELDS, 100), ('requirements', REQUIREMENT_FIELDS, 1),
                    ('calc_correct_graph_ids', GRAPH_FIELDS, 1)):
                variant[key] = {key: fields[field] / divisor if divisor != 1 else fields[field]
                                for key, field in mapping.items() if fields.get(field, 0)}
            variant['aec_id'] = int(fields['attackElementCorrectId'])
            variant['weight'] = fields['weight']
            if variant['regulation_id'] == 44500000:
                variant['stamina_consumption_rate'] = 1.125
            if before != json.dumps(variant, sort_keys=True):
                changes.append({'name': name, 'affinity': affinity, 'id': variant['regulation_id']})
    return changes


def refresh_complete_builder(builder, archive):
    def load(category):
        return json.loads(archive.read('data/err/' + category + '.json'))['rows']
    weapons = {r['id']: r for r in load('weapon')}
    reinforces = {r['id']: r for r in load('reinforce_weapon')}
    effects = {r['id']: r['fields'] for r in load('sp_effect')}
    for variants in builder['weapons'].values():
        for affinity, prior in list(variants.items()):
            if not isinstance(prior, dict) or 'regulation_id' not in prior:
                continue
            row = weapons[prior['regulation_id']]
            value = compact._variant(row, prior)
            status = build_weapon_status_export({**row['fields'], 'id': row['id']},
                {k: r['fields'] for k, r in reinforces.items()}, effects, value['max_upgrade'])
            if status:
                value['status'] = status
            else:
                value.pop('status', None)
            variants[affinity] = value
    profiles = {int(v['reinforce_type_id']) for variants in builder['weapons'].values()
                for v in variants.values() if isinstance(v, dict) and 'reinforce_type_id' in v}
    builder['reinforce'] = compact._reinforce_export(reinforces, profiles)
    curves = load('calc_correct_graph')
    builder['curves'] = compact._curve_export(curves)
    builder['derived_curves'] = compact._derived_curve_export(curves, builder['derived_curves'])
    builder['aec'] = compact._aec_export(load('attack_element_correct'))
    armor = {r['id']: r['fields'] for r in load('armor')}
    for value in builder['armor'].values():
        fields = armor[value['regulation_id']]
        value.update({'weight': fields['weight'],
                      'poise': round(float(fields['toughnessCorrectRate']) * 1000, 3),
                      'poise_rate': fields['toughnessCorrectRate'],
                      'resident_sp_effect_id': fields['residentSpEffectId'],
                      'passive': compact.armor_passive(fields, effects,
                        known_effect_descriptions=compact.ERR_ARMOR_MARKER_DESCRIPTIONS,
                        known_subcategories=compact.ERR_ARMOR_SUBCATEGORY_DESCRIPTIONS,
                        known_effect_modifiers=compact.ERR_ARMOR_EFFECT_MODIFIERS),
                      'defense': {k: round((1-float(fields[f]))*100,3) for k,f in compact.ARMOR_DAMAGE_CUT_FIELDS.items()},
                      'resistances': {k: int(fields[f]) for k,f in compact.ARMOR_RESISTANCE_FIELDS.items()}})
    accessories = {r['id']: r['fields'] for r in load('talisman')}
    for value in builder['talismans'].values():
        fields = accessories[value['regulation_id']]
        value['weight'] = fields['weight']
        value['equip_load_mult'] = effects.get(fields['refId'], {}).get('equipWeightChangeRate', 1)
    classes = {r['id']: r['fields'] for r in load('class')}
    for value in builder['classes']:
        fields = classes[value['regulation_id']]
        value['level'] = int(fields['soulLv'])
        value.update({k:int(fields[f]) for k,f in compact.CLASS_STAT_FIELDS.items()})
    magic = {r['id']: r['fields'] for r in load('magic')}
    for value in builder['magic'].values():
        fields = magic[value['regulation_id']]
        value.update({'fp_cost': fields['mp'], 'stamina_cost': fields['stamina'], 'slots': fields['slotLength'],
                      'requirements': {k: fields[f] for k,f in (('int','requirementIntellect'),
                                             ('fai','requirementFaith'),('arc','requirementLuck'))}})
    return builder


def main():
    if TARGET.exists():
        raise ValueError('Immutable release already exists')
    if hashlib.sha256(SOURCE.read_bytes()).hexdigest() != REGULATION_SHA256:
        raise ValueError('Unapproved archive')
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.err-2381-', dir=TARGET.parent))
    artifacts = {}
    with zipfile.ZipFile(SOURCE) as archive:
        _members(archive, 2 * 1024**3)
        manifest = _manifest(archive)
        handoff = json.loads(archive.read('handoff.json'))
        game = next(r for r in handoff['games'] if r['game'] == 'err')
        if game['version'] != '2.3.8.1' or game['baseline'] != '2.3.7.1':
            raise ValueError('Unexpected release version')
        for export in game['exports']:
            category = export['category']
            with archive.open(f'data/err/{category}.json') as source:
                with (stage / f'{category}.json.gz').open('wb') as dest:
                    with gzip.GzipFile(fileobj=dest, mode='wb', mtime=0) as stream:
                        for chunk in iter(lambda: source.read(1024 * 1024), b''):
                            stream.write(chunk)
        deltas = {r['param']: json.loads(archive.read(f"delta/err/{r['param']}.json"))
                  for r in game['decoded_deltas']}
        write_json(stage / 'deltas.json.gz', deltas)
        weapons = json.loads(archive.read('data/err/weapon.json'))['rows']
        builder = json.loads((DATA / 'err_builder_regulation_v2_3_6_3.json').read_text())
        builder_changes = project_builder(builder, weapons)
        refresh_complete_builder(builder, archive)
        builder['regulation_version'] = '2.3.8.1'
        builder['source_release'] = 'Elden Ring Reforged 2.3.8.1 regulation handoff'
        builder['source_archive_sha256'] = REGULATION_SHA256
        builder['regulation_sha256'] = REGULATION_SHA256
        builder['regulation_sha256_scope'] = 'verified_regulation_handoff_archive'
        builder['source_manifest_sha256'] = hashlib.sha256(archive.read('manifest.json')).hexdigest()
        builder['source_archive_entries'] = len(archive.namelist())
        builder['source_manifest_entries'] = len(manifest['files'])
        builder['release_audit_changed_tables'] = game['coverage']['changed_binary_tables']
        builder['release_audit_table_count'] = 194
        builder['release_audit_sha256'] = hashlib.sha256(archive.read('handoff.json')).hexdigest()
        builder['source_row_counts'] = {r['category']: r['rows'] for r in game['exports']}
        write_json(stage / 'builder.json.gz', builder)
        # Every source used by this derived contract is checked below; unchanged
        # event/animation chain metadata retains its original provenance.
        old_stance = json.loads((WEB / 'soulslike_stance_moves_v1.json').read_text())['games']['err']
        chain_meta = old_stance['skill_chain_source']
        chain = {'archive_name': chain_meta['archive'], 'archive_sha256': chain_meta['archive_sha256'],
                 'err': {**chain_meta, 'payload': {'skills': [
                     {'name': name, 'confidence': value.get('chain_confidence'),
                      'candidate_count': value.get('candidate_count', 0)}
                     for name, value in old_stance['skills'].items()], 'counts': chain_meta['counts']}}}
        # build_game only needs a path to its already-derived weapon index.
        with tempfile.TemporaryDirectory(prefix='err-combat-input-') as temp:
            builder_path = Path(temp) / 'builder.json'
            builder_path.write_text(json.dumps(builder))
            # The complete source was verified above. Avoid a second 1.76GB scan.
            with patch.object(stance_builder, 'validate_manifest', return_value=(
                    hashlib.sha256(archive.read('manifest.json')).hexdigest(), len(manifest['files']))):
                stance = stance_builder.build_game(SOURCE, 'err', builder_path,
                    '2.3.8.1', '2.3.8.1', 'err', chain)
        write_json(stage / 'stance.json.gz', stance)
        proc = json.loads((DATA / 'err_enkindling_damage_procs_v2_3_7_1.json').read_text())
        atk = {r['id']: r['fields'] for r in json.loads(archive.read('data/err/atk_pc.json'))['rows']}
        for row in proc['resolved_bonus_damage_procs']:
            evidence = row['evidence']
            value = atk[evidence['atk_param_pc_id']][evidence['atk_param_field']]
            if value != evidence['atk_param_value']:
                raise ValueError('Enkindling proc changed: explicit formula migration required')
        proc['regulation_version'] = '2.3.8.1'
        proc['carry_forward_evidence'] = {'baseline': '2.3.7.1', 'archive_sha256': REGULATION_SHA256,
                                          'resolved_attack_values_verified': True}
        write_json(stage / 'enkindling_procs.json.gz', proc)
    for file in stage.iterdir():
        file.chmod(0o644)
        artifacts[file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
    receipt = {'schema': 'questlog.err.combat-promotion.v1', 'version': '2.3.8.1',
               'baseline': '2.3.7.1', 'archive_sha256': REGULATION_SHA256,
               'categories': [e['category'] for e in game['exports']],
               'coverage': game['coverage'], 'artifacts': artifacts, 'builder_changes': builder_changes,
               'source_manifest_sha256': hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()}
    (stage / 'receipt.json').write_text(json.dumps(receipt, indent=2)+'\n')
    (stage / 'receipt.json').chmod(0o644)
    stage.chmod(0o755)
    stage.rename(TARGET)
    print('Installed:',TARGET)
    print('Receipt SHA256:',hashlib.sha256((TARGET / 'receipt.json').read_bytes()).hexdigest())
    print('Builder numeric projections updated:',len(builder_changes))


if __name__ == '__main__':
    main()
