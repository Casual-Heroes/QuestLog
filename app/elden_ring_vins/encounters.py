"""Pinned encounter evidence and exact entity/NPC joins; no ER/ERR fallback."""
from functools import lru_cache
import gzip
import hashlib
import json
from .release import ROOT, stored_record, stored_records, release


def npc_fields(identity):
    from .param_decode import decoded_row
    row=decoded_row('NpcParam',identity) if type(identity) is int else None
    return row.get('fields') if row else None


@lru_cache(maxsize=1)
def _index():
    pointer=json.loads((ROOT/'boss-evidence-active.json').read_text())
    if pointer['base_archive_sha256']!=release()[1]['archive_sha256']:
        raise ValueError('Cross-release encounter evidence')
    raw=(ROOT/'boss-evidence-index.json').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=pointer['index_sha256']:
        raise ValueError('Boss evidence checksum mismatch')
    return json.loads(raw)


@lru_cache(maxsize=160)
def _contract(identity):
    receipt=_index().get(identity)
    if receipt is None:return None
    key=hashlib.sha256(identity.encode()).hexdigest()
    raw=(ROOT/'boss-evidence'/(key+'.json.gz')).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=receipt:raise ValueError('Boss phase checksum mismatch')
    return json.loads(gzip.decompress(raw))


def _profile(cells,identity,ordinal,name,source):
    return {'ordinal':ordinal,'name':name,'hp':cells.get('hp'),'npc_param_id':identity,
        'stance':cells.get('superArmorDurability'),'profile_source':source,
        'status_resistance':{label:cells[key] for key,label in (
            ('resist_blood','bleed'),('resist_freeze','frost'),('resist_poison','poison'),
            ('resist_desease','scarlet_rot'),('resist_sleep','sleep'),('resist_madness','madness'),
            ('resist_curse','death_blight')) if key in cells},
        'defenses':[{'name':name,'value':cells[key]} for key,name in (
            ('def_phys','Physical'),('def_mag','Magic'),('def_fire','Fire'),('def_thunder','Lightning'),('def_dark','Holy')) if key in cells],
        'negation':[{'name':name,'value':round((1-float(cells[key]))*100,2)} for key,name in (
            ('neutralDamageCutRate','Physical'),('slashDamageCutRate','Slash'),('blowDamageCutRate','Strike'),
            ('thrustDamageCutRate','Pierce'),('magicDamageCutRate','Magic'),('fireDamageCutRate','Fire'),
            ('thunderDamageCutRate','Lightning'),('darkDamageCutRate','Holy')) if key in cells],
        'resident_effect_ids':[v for k,v in cells.items() if k.startswith('spEffectID') and type(v) is int and v>0],
        'effect_count':sum(1 for k,v in cells.items() if k.startswith('spEffectID') and type(v) is int and v>0),
        'scope':'base_npc_before_area_resident_event_or_ng_scaling','source_rows':{'NpcParam':identity}}


@lru_cache(maxsize=1)
def _entity_npcs():
    """Exact same-map actor bindings from all supplied published encounters."""
    candidates={}
    for row in stored_records('bosses'):
        boss=stored_record(row['stable_id'])
        for p in boss.get('exact_placements') or []:
            if type(p.get('entity_id')) is int and type(p.get('npc_param_id')) is int:
                key=(p.get('map_id') or boss['map_id'],p['entity_id'])
                candidates.setdefault(key,set()).add(p['npc_param_id'])
    return {key:next(iter(ids)) for key,ids in candidates.items() if len(ids)==1}


def encounter_evidence(stable_id):
    boss=stored_record(stable_id)
    if boss is None or not stable_id.startswith('erv:boss:'):raise ValueError('Unknown Vins boss')
    contracts=[];profiles=[];unresolved=[];seen=set()
    exact={p['entity_id']:p['npc_param_id'] for p in boss.get('exact_placements') or []
        if type(p.get('entity_id')) is int and type(p.get('npc_param_id')) is int}
    for encounter_id in boss.get('phase_contract_ids') or []:
        encounter=_contract(encounter_id)
        if encounter is None:
            unresolved.append({'encounter_id':encounter_id,'reason':'contract_not_supplied'});continue
        contracts.append(encounter)
        for phase in encounter.get('phases') or []:
            npc=phase.get('npc_param') or {};cells=npc.get('cells') or {}
            identity=npc.get('row_id',phase.get('npc_param_id'));source='supplied_phase_contract'
            if not cells:
                identity=exact.get(phase.get('combat_entity_id'))
                if identity is None:
                    identity=_entity_npcs().get((encounter.get('map_id') or boss.get('map_id'),phase.get('combat_entity_id')))
                entity_binding=None
                if identity is None:
                    from .param_decode import derived_index
                    entity_binding=derived_index().get('entities',{}).get(str(phase.get('combat_entity_id')))
                    if entity_binding:identity=entity_binding['npc_param_id']
                cells=npc_fields(identity) if type(identity) is int else None
                source='exact_placement_to_decoded_vins_npc'
                if entity_binding:source='globally_unique_supplied_enemy_to_decoded_vins_npc'
            if not cells:
                unresolved.append({'encounter_id':encounter_id,'ordinal':phase.get('ordinal'),
                    'entity_id':phase.get('combat_entity_id'),'name':phase.get('name'),
                    'reason':phase.get('combat_profile_status') or 'npc_profile_not_resolved'});continue
            signature=(identity,phase.get('ordinal'),phase.get('name'))
            if signature in seen:continue
            seen.add(signature)
            profile=_profile(cells,identity,phase.get('ordinal',1),phase.get('name') or boss['name'],source)
            profile.update(entity_id=phase.get('combat_entity_id'),primary_for_record=phase.get('combat_entity_id')==boss.get('entity_id'))
            if source=='globally_unique_supplied_enemy_to_decoded_vins_npc':profile['entity_binding']=entity_binding
            profiles.append(profile)
    if not profiles:
        # This is a mapped base character, NOT an invented phase resolution.
        for identity in sorted(set(exact.values())):
            cells=npc_fields(identity)
            if cells:
                profile=_profile(cells,identity,len(profiles)+1,boss['name'],
                    'exact_placement_base_character_not_complete_phase_model')
                profile.update(entity_id=boss.get('entity_id'),primary_for_record=True)
                profiles.append(profile)
    if not profiles:unresolved.append({'reason':'mapped_npc_profile_unavailable','npc_param_ids':boss.get('npc_param_ids') or []})
    from .param_decode import decoded_row
    npc_rows={str(p['npc_param_id']):decoded_row('NpcParam',p['npc_param_id']) for p in profiles}
    return {'game':'erv','version':'1.9.1','base_archive_sha256':release()[1]['archive_sha256'],
        'decoded_npc_rows':npc_rows,
        'contracts':contracts,'phases':profiles,'unresolved':unresolved,
        'coverage':{'mapped_base_available':bool(profiles),'linked_contracts':len(contracts),
            'unresolved_phase_count':len(unresolved),'effective_matchup_calculated':False},
        'calculation_note':'Base character statistics and encounter evidence; no unvalidated final HP, immunity, damage or proc prediction.'}


def phases_for(stable_id):return encounter_evidence(stable_id)['phases']
