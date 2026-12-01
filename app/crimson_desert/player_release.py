"""R11 player-only reader. Missing aliases never fall back to source records."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from . import wiki_data

PUBLIC_FIELDS=frozenset({'id','variant_id','slug','name','description','item_class','equip_type',
    'rarity','tier','slots','icon_url','icon_available','dyeable','can_use_in_builder',
    'builder_eligible','stats_by_tier','default_stats_tier','show_stat_cards',
    'show_enhancement_section','show_upgrade_comparison','show_passive_links',
    'show_source_evidence','show_prices','prices','price_label','acquisition','stores',
    'recipes','variant_ids','quest_memory_titles'})


class PlayerRelease:
    def __init__(self,root=None):
        self.root=Path(root) if root is not None else wiki_data.ROOT
        manifest=json.loads((self.root/'site/site-manifest.json').read_text())
        if manifest.get('build')!='1.0.0.3479' or manifest.get('revision')!='r11':
            raise ValueError('Expected R11 player release')
        self.artifacts={a['path']:a for a in manifest['artifacts']}
        self.cache={}

    def rows(self,name):
        if name not in ('player-equipment.jsonl','player-identity-map.jsonl'):
            raise ValueError('Not a player feed')
        if name not in self.cache:
            path=self.root/'site'/name;expected=self.artifacts['site/'+name]
            with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
            if path.stat().st_size!=expected['bytes'] or digest!=expected['sha256']:
                raise ValueError('Player feed integrity mismatch')
            with path.open() as stream:rows=[json.loads(line) for line in stream if line.strip()]
            if len(rows)!=expected['records']:raise ValueError('Player feed count mismatch')
            if name=='player-equipment.jsonl' and any(set(row)-PUBLIC_FIELDS for row in rows):
                raise ValueError('Unexpected fields in player projection')
            self.cache[name]=rows
        return self.cache[name]

    @property
    def aliases(self):
        if 'aliases' not in self.cache:
            self.cache['aliases']={r['source_variant_id']:r['canonical_equipment_variant_id']
                for r in self.rows('player-identity-map.jsonl')}
        return self.cache['aliases']

    def catalog(self,package=None,category=None,query=''):
        needle=str(query).casefold().strip()
        return tuple(r for r in self.rows('player-equipment.jsonl')
            if (package is None or r['variant_id'].startswith(package+':iteminfo:'))
            and (category is None or r['item_class']==category)
            and (not needle or needle in (r['name']+' '+r['description']).casefold()))

    def equipment(self,source_variant_id):
        canonical=self.aliases.get(source_variant_id)
        if canonical is None:return None
        if 'by_variant' not in self.cache:
            self.cache['by_variant']={r['variant_id']:r for r in self.catalog()}
        return self.cache['by_variant'].get(canonical)

    def _archive_rows(self,name):
        """Explicit operator use only; never called by catalog/equipment."""
        if name not in ('source-wiki-equipment.jsonl','builder-equipment.jsonl'):
            raise ValueError('Unknown archive feed')
        path=self.root/'site'/name;expected=self.artifacts['site/'+name]
        with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        if path.stat().st_size!=expected['bytes'] or digest!=expected['sha256']:
            raise ValueError('Source archive integrity mismatch')
        with path.open() as stream:
            for line in stream:
                if line.strip():yield json.loads(line)

    def source_catalog(self):
        return self._archive_rows('source-wiki-equipment.jsonl')

    def source_equipment(self,variant_id):
        return next((r for r in self._archive_rows('builder-equipment.jsonl') if r['variant_id']==variant_id),None)


@lru_cache(maxsize=1)
def player_release():
    return PlayerRelease()


WikiRelease=PlayerRelease
