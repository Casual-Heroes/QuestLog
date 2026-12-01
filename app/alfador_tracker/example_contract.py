"""Offline synthetic editor examples using public catalogs; never player rows.

Not an endpoint and not a credential/consent mechanism. Caller supplies the
read-only catalog connection; the owner/build loader is process-locally replaced
only while constructing a fictitious, non-capability example identity.
"""
from copy import deepcopy
from unittest.mock import patch
from . import editing, reads


def example_editor(db,game):
    if game not in reads.TABLES:raise ValueError('Unsupported example game')
    catalogs={category:editing._records(db,game,category) for category in editing.CATEGORIES}
    row={'id':1,'user_id':-1,'name':'Desktop integration example - '+game,
         'description':'Synthetic contract fixture, not a saved player build or gameplay recommendation.',
         'created_at':1793750400,'updated_at':1793750400,'is_public':False,
         'level_override_enabled':False,'playstyle_tag':'pve',**{key:10 for key in reads.STATS}}
    profile=catalogs['classes'][0]
    row.update(class_id=profile['selection_value'],total_level=profile['details']['starting_level'],
               **{key:profile['details'][key] for key in reads.STATS})
    weapon=next(record for record in catalogs['weapons'] if record['details'].get('affinities'))
    paths=weapon['details']['affinities']
    row.update(rh1_weapon_id=weapon['selection_value'],rh1_affinity='Standard' if 'Standard' in paths else next(iter(paths)),
               weapon_upgrade_levels={'rh1':0},spells=[catalogs['spells'][0]['selection_value']])
    for slot in ('helm','chest','gauntlet','leg'):
        record=next(value for value in catalogs['armor'] if value['slot']==slot)
        row[slot+'_id']=record['selection_value']
    row['talisman_1_id']=catalogs['talismans'][0]['selection_value']
    for field,category,index in (('spirit_ash_name','spirits',0),('tear_1_name','tears',0),('tear_2_name','tears',1)):
        row[field]=catalogs[category][index]['selection_value']
    if game=='err':
        row.update(fortune_name=catalogs['fortunes'][0]['selection_value'],
                   minor_fortune_name=catalogs['fortunes'][1]['selection_value'],
                   curio_selections={catalogs['curios'][0]['selection_value']:{'effectIndex':0,'active':False}},
                   rune_inventory=[{'name':catalogs['runeforging'][0]['selection_value'],'copies':0}])
    public='example_'+game+'_build_0000000000000001'
    def load(db_,owner,identity,lock=False):
        if db_ is not db or owner!=-1 or identity!=public or lock:raise ValueError('Example loader cannot access another resource')
        return {'game':game,'source_id':1},deepcopy(row)
    with patch.object(editing,'_load',side_effect=load),patch.object(editing,'_records',side_effect=lambda db_,g,c:catalogs[c] if db_ is db and g==game else []):
        result=editing.editor(db,-1,public)
        editing.validate(db,game,deepcopy(result['build']),set(result['build']))
    return result
