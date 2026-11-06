"""Lazy access to source-verified Vins encounter evidence, never ER/ERR profiles."""
import gzip
import hashlib
import json
from .release import ROOT, record, release


def phases_for(stable_id):
    boss=record(stable_id)
    if boss is None or not stable_id.startswith('erv:boss:'):
        raise ValueError('Unknown Vins boss')
    pointer=json.loads((ROOT/'boss-evidence-active.json').read_text())
    if pointer['base_archive_sha256']!=release()[1]['archive_sha256']:
        raise ValueError('Cross-release encounter evidence')
    raw=(ROOT/'boss-evidence-index.json').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=pointer['index_sha256']:
        raise ValueError('Boss evidence checksum mismatch')
    index=json.loads(raw);phases=[]
    for encounter_id in boss.get('phase_contract_ids') or []:
        receipt=index.get(encounter_id)
        if receipt is None:continue
        key=hashlib.sha256(encounter_id.encode()).hexdigest()
        raw=(ROOT/'boss-evidence'/ (key+'.json.gz')).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=receipt:
            raise ValueError('Boss phase checksum mismatch')
        encounter=json.loads(gzip.decompress(raw))
        for phase in encounter.get('phases') or []:
            npc=phase.get('npc_param') or {};cells=npc.get('cells') or {}
            if not cells:continue
            phases.append({'ordinal':phase['ordinal'],'name':phase.get('name') or npc.get('row_name') or boss['name'],
                'hp':cells.get('hp'),'npc_param_id':npc.get('row_id'),
                'stance':cells.get('superArmorDurability'),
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
                'effect_count':sum(1 for key,value in cells.items() if key.startswith('spEffectID') and isinstance(value,int) and value>0)})
    return phases
