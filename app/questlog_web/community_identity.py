"""Canonical identity helpers for multi-platform QuestLog communities."""

import re


def normalize_community_name(value):
    """Return a stable fallback identity component for legacy community rows."""
    return re.sub(r'[^a-z0-9]+', '-', str(value or '').casefold()).strip('-')


def logical_community_key(community, grouped_name_aliases=None):
    """Identify one community independently of its Discord/Fluxer/etc. rows.

    ``community_group_id`` is authoritative. Older rows without that value fall
    back to owner plus normalized name so separate platform connections do not
    inflate community totals.
    """
    group_id = getattr(community, 'community_group_id', None)
    owner_id = getattr(community, 'owner_id', None)
    normalized_name = normalize_community_name(getattr(community, 'name', ''))
    owner_name = (owner_id, normalized_name) if normalized_name else None

    if group_id is not None:
        return ('group', group_id)
    if grouped_name_aliases and owner_name in grouped_name_aliases:
        return ('group', grouped_name_aliases[owner_name])
    if owner_name:
        return ('owner_name', owner_id, normalized_name)

    row_id = getattr(community, 'id', None)
    return ('row', row_id if row_id is not None else id(community))


def group_community_rows(communities):
    """Group platform connection rows into logical communities, preserving order."""
    rows = list(communities)
    name_group_ids = {}
    ambiguous_names = set()
    for community in rows:
        group_id = getattr(community, 'community_group_id', None)
        normalized_name = normalize_community_name(getattr(community, 'name', ''))
        if group_id is None or not normalized_name:
            continue
        owner_name = (getattr(community, 'owner_id', None), normalized_name)
        previous = name_group_ids.get(owner_name)
        if previous is not None and previous != group_id:
            ambiguous_names.add(owner_name)
        else:
            name_group_ids[owner_name] = group_id
    for owner_name in ambiguous_names:
        name_group_ids.pop(owner_name, None)

    groups = {}
    for community in rows:
        key = logical_community_key(community, name_group_ids)
        groups.setdefault(key, []).append(community)
    return list(groups.values())


def representative_community(group):
    """Choose the best display row without combining overlapping member counts."""
    return max(group, key=lambda community: (
        bool(getattr(community, 'is_primary', False)),
        getattr(community, 'network_status', '') == 'approved',
        bool(getattr(community, 'is_active', False)),
        not bool(getattr(community, 'is_banned', False)),
        bool(getattr(community, 'allow_discovery', False)),
        int(getattr(community, 'member_count', 0) or 0),
    ))


def dedupe_community_rows(communities):
    """Return one representative row for every logical community."""
    return [representative_community(group) for group in group_community_rows(communities)]


def logical_community_count(communities):
    """Count communities rather than their platform connection rows."""
    return len(group_community_rows(communities))
