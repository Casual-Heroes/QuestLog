"""Build immutable, indexed public-data projections without runtime corpus scans."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sqlite3


def rows(path):
    with path.open(encoding='utf-8') as f:
        for line in f:
            if line.strip():yield json.loads(line)


def label(value):
    if isinstance(value,dict):return str(value.get('en') or value.get('default') or '')
    return str(value or '')


def external_id(package,key):
    return str(key) if package=='base' else 'dlc_01-'+str(key)


def compact(row):
    keep=('id','slug','package','name','description','class','equip_type','tier','icon','slots',
        'passive_skills','socket','catalog_data','store_availability','refinement_recipes',
        'acquisition_evidence','field_confidence','calculation_status','provenance',
        'builder_eligible','eligibility_basis','runtime_eligibility_verified','conversion_recipes',
        'variant_id','package_view','wiki')
    result={k:row.get(k) for k in keep}
    # Only complete handoff-validated stat/tier totals reach player-facing stats.
    result['stats_by_tier']={tier:[{'stat_id':v['stat_id'],'stat_name':v['stat_name'],
        'display_value':v['display_value'],'validated':True,'kind':'verified_display_total',
        'validation':v.get('validation')} for v in totals.values()
        if v.get('validation')=='all_components_verified' and v.get('display_value') is not None]
        for tier in row.get('stats_by_tier',{})
        for totals in (row.get('verified_display_stats_by_tier',{}).get(tier,{}),)}
    result['unverified_stat_tiers']=[k for k in row.get('stats_by_tier',{}) if k not in result['stats_by_tier']]
    return result


def legacy_layouts(root):
    root=Path(root)
    value={row['variant_id']:list(row.get('stats_by_tier',{})) for row in rows(root/'site/builder-equipment.jsonl')}
    (root/'runtime/legacy-tier-layouts.json').write_text(json.dumps(value,separators=(',',':'))+'\n')


def build(root):
    root=Path(root);target=root/'runtime'
    if target.exists():raise FileExistsError('Runtime projection already exists')
    target.mkdir()
    manifest=json.loads((root/'site/site-manifest.json').read_text())
    if manifest.get('revision') not in ('r10','r11') or manifest.get('build')!='1.0.0.3479':raise ValueError('Wrong release')
    counts=Counter()
    db=sqlite3.connect(target/'evidence.sqlite3')
    try:
        db.executescript('''
            PRAGMA journal_mode=DELETE;
            CREATE TABLE records(domain TEXT NOT NULL,position INTEGER NOT NULL,
                identity TEXT NOT NULL,name TEXT NOT NULL,search TEXT NOT NULL,payload TEXT NOT NULL);
            CREATE INDEX records_domain ON records(domain,position);
            CREATE INDEX records_identity ON records(domain,identity);
            CREATE VIRTUAL TABLE search_index USING fts5(name,search,content='records',content_rowid='rowid');
        ''')
        feeds={p.stem:p for p in sorted((root/'normalized').glob('*.jsonl'))}
        feeds.update({k:root/'site'/v for k,v in {
            'raw-equipment':'builder-equipment.jsonl','wiki-equipment':'wiki-equipment.jsonl',
            'identity-map':'wiki-identity-map.jsonl','acquisition':'wiki-acquisition.jsonl',
            'acquisition-review':'acquisition-review.jsonl','locations':'conditional-source-locations.jsonl',
            'equipment-families':'wiki-equipment-families.jsonl',
            'quest-location-review':'wiki-quest-location-source-review.jsonl'}.items()})
        for domain,path in feeds.items():
            for n,row in enumerate(rows(path)):
                package=str(row.get('package') or row.get('source_package') or 'base')
                key=row.get('key',row.get('id',row.get('character_key',row.get('recipe_key',n))))
                identity=str(row.get('variant_id') or row.get('source_variant_id') or package+':'+str(key))
                name=label(row.get('name') or row.get('item_name') or row.get('recipe_name') or row.get('internal_name'))
                search=' '.join((identity,str(key),label(row.get('description')),label(row.get('item_desc')),
                    str(row.get('slug') or row.get('string_key') or '')))
                payload=json.dumps(row,ensure_ascii=False,separators=(',',':'))
                cursor=db.execute('INSERT INTO records VALUES (?,?,?,?,?,?)',(domain,n,identity,name,search,payload))
                db.execute('INSERT INTO search_index(rowid,name,search) VALUES (?,?,?)',(cursor.lastrowid,name,search))
                counts[domain]+=1
            db.commit()
        for source,dest in (('wiki-equipment.jsonl','equipment.jsonl'),('builder-equipment.jsonl','source-equipment.jsonl')):
            with (target/dest).open('x',encoding='utf-8') as out:
                for row in rows(root/'site'/source):out.write(json.dumps(row if manifest['revision']=='r11' and source=='wiki-equipment.jsonl' else compact(row),ensure_ascii=False,separators=(',',':'))+'\n')
        metadata={'build':manifest['build'],'revision':manifest['revision'],'domains':dict(counts),
            'source_manifest_sha256':hashlib.sha256((root/'site/site-manifest.json').read_bytes()).hexdigest(),
            'projection_schema':1,'read_only_runtime':True}
        (target/'metadata.json').write_text(json.dumps(metadata,indent=2)+'\n')
        legacy_layouts(root)
        print(json.dumps({'indexed_records':sum(counts.values()),'domains':len(counts),'runtime':str(target)}))
    finally:db.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path);build(p.parse_args().root)
