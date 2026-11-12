"""Snapshot-only access to the existing ER/ERR engines, not an auth bypass.

Ingress authenticates its own audience. This module neither constructs a Core
principal nor forwards requests to decorated Core views. Private selectors are
never accepted; hydration is through the site's fixed catalog implementation.
"""
from . import game_services as s


OPERATIONS = {
    'elden_ring': ('weapon-compare', 'boss-matchup'),
    'err': ('weapon-compare', 'weapon-rankings', 'catalyst-rankings',
            'spell-compare', 'boss-matchup', 'build-audit'),
}
OPTION_FIELDS = {
    'weapon-compare': {'weapons','objectives'},
    'weapon-rankings': {'affinity','wield_mode','weapon_scope','objective','include_unusable','innate_status','limit','offset'},
    'catalyst-rankings': {'limit'},
    'spell-compare': {'spells','catalyst','objectives'},
    'boss-matchup': {'boss','matchup_options'},
    'build-audit': {'objectives','sections','affinity','wield_mode','constraints'},
}


def calculate(game, operation, snapshot, options, owner):
    from . import views as v
    if operation not in OPERATIONS.get(game, ()):
        s.fail('unsupported_calculation',422)
    s.exact(options, OPTION_FIELDS[operation])
    s.bounded(snapshot)
    snapshot=v._validated_analysis_snapshot(snapshot)
    # Fixed snapshot branch; no saved build ID, share token or owner override.
    snapshot,equipment,build=v._boss_matchup_inputs(owner,game,{'build_snapshot':snapshot})
    analysis=v.analyze_build(game,snapshot,equipment,build=build)
    if operation=='weapon-compare':
        objectives=v._validated_build_audit_list(options.get('objectives'),name='objectives',
            allowed=v.WEAPON_COMPARE_OBJECTIVES,default=('sheet_ar',))
        return v.compare_weapons(analysis,options.get('weapons'),objectives)
    if operation=='weapon-rankings':
        if 'include_unusable' in options and type(options['include_unusable']) is not bool:
            s.fail('invalid_boolean')
        return v.weapon_rankings(analysis,affinity=options.get('affinity'),
            wield_mode=options.get('wield_mode','dual_wield'),weapon_scope=options.get('weapon_scope','melee'),
            objective=options.get('objective','sheet_ar'),include_unusable=options.get('include_unusable',False),
            innate_status=options.get('innate_status',''),limit=s.integer(options.get('limit',25),1,50),
            offset=s.integer(options.get('offset',0),0,100000))
    if operation=='catalyst-rankings':
        return v.catalyst_rankings(analysis,limit=s.integer(options.get('limit',25),1,50))
    if operation=='spell-compare':
        objectives=v._validated_build_audit_list(options.get('objectives'),name='objectives',
            allowed=v.SPELL_OBJECTIVES,default=('relative_power',))
        return v.compare_spells(analysis,options.get('spells'),catalyst=options.get('catalyst'),objectives=objectives)
    if operation=='boss-matchup':
        return v.boss_matchup_analysis(game,snapshot,equipment,
            v._validated_boss_selector(options.get('boss')),
            options=v._validated_boss_options(options.get('matchup_options')),build=build)
    objectives=v._validated_build_audit_list(options.get('objectives'),name='objectives',
        allowed=v.BUILD_AUDIT_OBJECTIVES,default=('sheet_ar','survivability'))
    sections=v._validated_build_audit_list(options.get('sections'),name='sections',
        allowed=v.BUILD_AUDIT_SECTIONS,default=v.BUILD_AUDIT_SECTIONS)
    constraints=v._validated_build_audit_constraints(options.get('constraints'))
    if constraints['owned_items_only']:s.fail('unsupported_owned_items_constraint',422)
    wield=options.get('wield_mode','dual_wield')
    if wield not in {'single','dual_wield'}:s.fail('unsupported_wield_mode')
    affinity=options.get('affinity','Standard')
    if not isinstance(affinity,str) or not 1<=len(affinity)<=80:s.fail('invalid_affinity')
    return v.calculate_build_audit(analysis,snapshot,equipment,objectives=objectives,
        affinity=affinity,wield_mode=wield,sections=sections,constraints=constraints)
