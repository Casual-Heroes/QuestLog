"""Native weapon status classification, independent of applied affinities."""
STATUS_LABELS = {'bleed':'Bleed','frost':'Frost','poison':'Poison','scarlet_rot':'Scarlet Rot',
                 'sleep':'Sleep','madness':'Madness','death_blight':'Death Blight'}


def native_status_profile(regulation, name):
    variants = (regulation.get('weapons') or {}).get(name) or {}
    affinity = 'Standard' if 'Standard' in variants else next(iter(variants), None) if len(variants) == 1 else None
    if affinity is None:
        return {'innate_statuses': [], 'native_status_verified': False, 'native_affinity': None}
    levels = ((variants[affinity].get('status') or {}).get('base_by_level') or [])
    if isinstance(levels, dict):
        levels = levels.values()
    statuses = sorted({key for row in levels if isinstance(row, dict)
                       for key,value in row.items() if key in STATUS_LABELS and isinstance(value,(int,float)) and value > 0})
    return {'innate_statuses': statuses, 'native_status_verified': True, 'native_affinity': affinity}


def validate_innate_status(value):
    value = str(value or '').strip().casefold()
    if value not in ('', 'any', 'none', *STATUS_LABELS):
        raise ValueError('Unknown innate status filter')
    return value


def matches_innate_status(profile, selected):
    if not selected:
        return True
    if not profile.get('native_status_verified'):
        return False
    statuses = profile.get('innate_statuses') or []
    return bool(statuses) if selected == 'any' else not statuses if selected == 'none' else selected in statuses


def filter_weapon_rows(rows, params, stats, affinity='best'):
    import math
    native = validate_innate_status(params.get('innate_status'))
    path = params.get('upgrade_path', '')
    if path not in ('', 'standard', 'somber'):
        raise ValueError('Unknown upgrade path')
    maximum = params.get('max_weight', '')
    maximum = float(maximum) if maximum != '' else None
    if maximum is not None and (not math.isfinite(maximum) or not 0 <= maximum <= 1000):
        raise ValueError('Invalid maximum weight')
    short={'str':'strength','dex':'dexterity','int':'intelligence','fai':'faith','arc':'arcane'}
    return [r for r in rows if matches_innate_status(r,native)
            and (not path or int(r.get('max_upgrade') or 0)==(10 if path=='somber' else 25))
            and (maximum is None or float(r.get('weight') or 0)<=maximum)
            and (params.get('usable_only')!='1' or all(float(value or 0)<=float(stats.get(short.get(key,key),1)) for key,value in (r.get('requirements') or {}).items()))
            and (params.get('compatible_only')!='1' or affinity=='best' or affinity in (r.get('available_affinities') or []))]
