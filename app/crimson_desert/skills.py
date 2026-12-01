"""Reviewed skill families with exact source aliases and variant-aware filters."""
from functools import lru_cache
import hashlib
import json
import re

from . import wiki_data

ARCHIVE_SHA256 = 'd526ae8a676a738ea71fa57509d2f543fda5014d824071be4a0f430f43fbd577'
ROOT = wiki_data.ROOT.parent / '3479-r11-player-skills-r3'
REVISION = 'player-skills-r3'
FEEDS = {'skills': 'site/skill-families.jsonl', 'aliases': 'site/skill-aliases.jsonl',
         'pages': 'site/skill-page-aliases.jsonl', 'retired': 'review/retired-skill-pages.jsonl'}
CHARACTERS = ('Damiane', 'Kliff', 'Oongka')
VARIANT_FIELDS = ('source_id', 'name', 'package', 'rank', 'description', 'show_description',
    'characters', 'skill_trees', 'max_level', 'show_level_limit', 'level_descriptions',
    'parent_source_id', 'section_kind', 'context_kind', 'icon_url', 'show_icon')


def validate_catalog(families, aliases):
    ids = {r['id'] for r in families}
    if len(ids) != len(families):
        raise ValueError('Duplicate skill family')
    sources = {}
    for family in families:
        if not re.fullmatch(r'skill-family:[a-z0-9-]{1,100}', family['id']) or not family['name'].strip():
            raise ValueError('Invalid skill family identity')
        if not 1 <= len(family['variants']) <= 100:
            raise ValueError('Skill variant bound exceeded')
        for variant in family['variants']:
            source = variant['source_id']
            if not re.fullmatch(r'(base|dlc/dlc_01):skill:\d+', source) or not source.startswith(variant['package']+':skill:') or source in sources:
                raise ValueError('Duplicate or invalid source skill')
            if any(c not in CHARACTERS for c in variant['characters']):
                raise ValueError('Unreviewed character')
            if not variant['description'] or any(token in variant['description'] for token in ('{Key:', '[control binding]', '{StaticInfo:')):
                raise ValueError('Unresolved skill control text')
            if len(variant['level_descriptions']) > 100:
                raise ValueError('Skill level description bound exceeded')
            sources[source] = family['id']
        if any(link['id'] not in ids for link in family['related_skills']):
            raise ValueError('Unresolved related skill')
    alias_map = {r['source_id']: r['family_id'] for r in aliases}
    if len(alias_map) != len(aliases) or alias_map != sources:
        raise ValueError('Skill aliases do not exactly preserve source variants')
    return alias_map


def validate_page_aliases(families, aliases, pages, retired):
    active={r['id'] for r in families}
    old=set();retired_ids=set();sources={r['source_id'] for r in aliases}
    for row in pages:
        identity=row['alias_id']
        if (not re.fullmatch(r'skill-family:[a-z0-9-]{1,100}',identity)
                or row['alias_slug']!=identity.removeprefix('skill-family:')
                or identity in active or identity in old or row['family_id'] not in active):
            raise ValueError('Invalid or ambiguous old skill page alias')
        old.add(identity)
    for row in retired:
        if (row['id'] in active or row['id'] in old or row['id'] in retired_ids
                or row['slug']!=row['id'].removeprefix('skill-family:')
                or any(source in sources for source in row['source_ids'])):
            raise ValueError('Retired skill exposed or ambiguously redirected')
        retired_ids.add(row['id'])


@lru_cache(maxsize=1)
def release():
    receipt = json.loads((ROOT/'installation.json').read_text())
    manifest_bytes = (ROOT/'manifest.json').read_bytes()
    if receipt['archive_sha256'] != ARCHIVE_SHA256 or receipt['baseline_manifest_sha256'] != wiki_data.MANIFEST_SHA256 or hashlib.sha256(manifest_bytes).hexdigest() != receipt['manifest_sha256']:
        raise ValueError('Skill release identity mismatch')
    entries = {r['path']: r for r in json.loads(manifest_bytes)['artifacts']}
    feeds = {}
    for key, name in FEEDS.items():
        path = ROOT/name
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        expected = entries[name]
        if path.stat().st_size != expected['bytes'] or digest != expected['sha256']:
            raise ValueError('Skill feed integrity mismatch')
        with path.open() as stream:
            feeds[key] = [json.loads(line) for line in stream if line.strip()]
        if len(feeds[key]) != expected['records']:
            raise ValueError('Skill feed count mismatch')
    aliases = validate_catalog(feeds['skills'], feeds['aliases'])
    validate_page_aliases(feeds['skills'],feeds['aliases'],feeds['pages'],feeds['retired'])
    return {row['id']: row for row in feeds['skills']}, aliases


@lru_cache(maxsize=1)
def page_aliases():
    release()
    data=(ROOT/FEEDS['pages']).read_bytes()
    manifest=json.loads((ROOT/'manifest.json').read_bytes())
    expected=next(r for r in manifest['artifacts'] if r['path']==FEEDS['pages'])
    if hashlib.sha256(data).hexdigest()!=expected['sha256']:
        raise ValueError('Skill page alias integrity mismatch')
    rows=[json.loads(line) for line in data.decode().splitlines() if line.strip()]
    return {row['alias_id']:row['family_id'] for row in rows}


def level_ranges(levels):
    output = []
    for row in levels:
        level, description = row['level'], row['description']
        if output and isinstance(level, int) and output[-1]['to_level'] is not None and level == output[-1]['to_level']+1 and description == output[-1]['description']:
            output[-1]['to_level'] = level
        else:
            output.append({'from_level': level, 'to_level': level, 'description': description})
    return output


def display_name(name):
    if '{' not in name:
        return name
    # The reviewed description preserves the effect; do not invent controls
    # from unresolved action IDs embedded in an older localized title.
    title = name.split('(', 1)[0].strip()
    context = re.search(r'\b((?:while|during)\s+[^{}()]+)', name)
    return title + (' ('+context[1].strip()+')' if context else '')


def normalize_character(character):
    return {name.casefold():name for name in CHARACTERS}.get(str(character or '').strip().casefold(),'')


def _assemble(family,variants,selected=''):
    roots=[v for v in variants if v['section_kind']!='upgrade'] or variants
    descriptions=list(dict.fromkeys(v['description'] for v in roots if v['description']))
    limits={v['max_level'] for v in roots}
    maximum=next(iter(limits)) if len(limits)==1 else None
    fields=('name','description','max_level','level_descriptions','section_kind')
    sections={}
    for variant in variants:
        signature=json.dumps({k:variant[k] for k in fields},sort_keys=True)
        if signature not in sections:
            sections[signature]={k:variant[k] for k in ('name','description','max_level','show_level_limit','section_kind')}
            sections[signature].update(level_ranges=level_ranges(variant['level_descriptions']),
                show_level_details=len({r['description'] for r in variant['level_descriptions']})>1,
                show_description=bool(variant['description']) and not(len(descriptions)==1 and variant['description']==descriptions[0]),
                packages=[],source_ids=[],characters=[],skill_trees=[],character_contexts=[])
        section=sections[signature]
        for target,values in (('packages',[variant['package']]),('source_ids',[variant['source_id']]),
                              ('characters',variant['characters']),('skill_trees',variant['skill_trees'])):
            for value in values:
                if value not in section[target]:section[target].append(value)
        context={'characters':variant['characters'],'skill_trees':variant['skill_trees']}
        if context not in section['character_contexts']:section['character_contexts'].append(context)
    characters=sorted({c for v in variants for c in v['characters']})
    fingerprints={c:sorted({json.dumps({k:v[k] for k in fields},sort_keys=True)
        for v in variants if not v['characters'] or c in v['characters']}) for c in characters}
    useful=len(characters)>1 and len({tuple(values) for values in fingerprints.values()})>1
    identity=family['id'].removeprefix('skill-family:')
    return {'id':identity,'family_id':family['id'],'name':family['name'],
        'description':descriptions[0] if len(descriptions)==1 else None,'show_description':len(descriptions)==1,
        'variants':variants,'sections':list(sections.values()),'show_variant_sections':len(sections)>1,
        'packages':sorted({v['package'] for v in variants}),'package':None,
        'characters':characters,'character_filter':selected,'selected_character':selected or None,
        'show_character_filter':useful,'character_choices':characters if useful else [],
        'show_source_version_filter':False,'show_source_notes':False,
        'max_level':maximum,'show_level_limit':maximum is not None and maximum>1,
        'icon_url':None,'show_icon':False,'show_source_evidence':False,
        'category':'skills','item_class':'skills','equip_type':'Skill','relationships':[],'details':[],
        'text_variants':[],'skill_revision':REVISION,
        'database_url':'https://questlog.casual-heroes.com/soulslike/database/crimson-desert/skills/'+identity+'/',
        'related_skills':[],'availability':'authored_record_not_runtime_unlock_proof'}


def _related(row,family):
    families,_=release()
    row['related_skills']=[{'id':link['id'].removeprefix('skill-family:'),
        'name':families[link['id']]['name'],
        'database_url':'https://questlog.casual-heroes.com/soulslike/database/crimson-desert/skills/'+link['id'].removeprefix('skill-family:')+'/'}
        for link in family['related_skills']]
    return row


@lru_cache(maxsize=32)
def _catalog(package='all',character='',administrative=False):
    if administrative and package not in ('all','base','dlc/dlc_01'):
        raise ValueError('Unknown administrative skill source package')
    character=normalize_character(character)
    families,_=release();output=[]
    for family in families.values():
        variants=[{key:v[key] for key in VARIANT_FIELDS} for v in family['variants']
            if (not administrative or package=='all' or v['package']==package)
            and (not character or not v['characters'] or character in v['characters'])]
        if variants:output.append(_related(_assemble(family,variants,character),family))
    return tuple(output)


def catalog(query='',package='all',character=''):
    # Old source-package links are accepted, but never treated as gameplay rules.
    terms=str(query).casefold().split()[:12]
    return tuple(row for row in _catalog(character=normalize_character(character))
        if all(term in ' '.join([row['name'],*(v['name']+' '+v['description'] for v in row['variants'])]).casefold() for term in terms))


def source_catalog(query='',package='all',character=''):
    """Administrative/research use only; no new public raw-data route."""
    package={'':'all','base game':'base','dlc':'dlc/dlc_01'}.get(str(package or 'all').strip().casefold(),str(package or 'all').strip().casefold())
    terms=str(query).casefold().split()[:12]
    return tuple(row for row in _catalog(package,normalize_character(character),True)
        if all(term in ' '.join([row['name'],*(v['name']+' '+v['description'] for v in row['variants'])]).casefold() for term in terms))


def skill(identity,package='all',character=''):
    families,aliases=release();source=str(identity)
    if re.fullmatch(r'\d+',source):source='base:skill:'+source
    elif re.fullmatch(r'dlc_01-\d+',source):source='dlc/dlc_01:skill:'+source[7:]
    family_id=aliases.get(source,source if source.startswith('skill-family:') else 'skill-family:'+source)
    family=families.get(page_aliases().get(family_id,family_id))
    if family is None:return None
    full=_assemble(family,family['variants'])
    selected=normalize_character(character) if full['show_character_filter'] else ''
    if selected not in full['character_choices']:selected=''
    variants=[{key:v[key] for key in VARIANT_FIELDS} for v in family['variants']
        if not selected or not v['characters'] or selected in v['characters']]
    result=_related(_assemble(family,variants,selected),family)
    result.update(show_character_filter=full['show_character_filter'],character_choices=full['character_choices'])
    return result


def status():
    _,aliases=release()
    return {'revision':REVISION,'archive_sha256':ARCHIVE_SHA256,'family_pages':len(catalog()),
        'named_variants':len(aliases),'base_pages':len(source_catalog(package='base')),
        'dlc_pages':len(source_catalog(package='dlc/dlc_01')),'characters':list(CHARACTERS),
        'lookup_parameter':'id','source_aliases_supported':True,'page_aliases':len(page_aliases()),
        'source_package_filter':'administrative_only','mechanical_equivalence_inferred':False,'verified_icons':False}
